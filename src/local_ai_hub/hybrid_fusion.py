"""Deterministic Hybrid Retrieval Fusion Engine (BM25/FTS5, Dense Embeddings,
Identifier/Symbol Matching, Heading Boosts, and Near-Duplicate Pruning).

Fuses independent lexical, dense embedding (Nomic v2 MoE 256d), and optional AST
symbol graph rankings using intent-aware Reciprocal Rank Fusion (RRF) with
bounded deterministic boosts. Replaces mandatory neural cross-encoder reranking.
"""

from __future__ import annotations

import collections
import math
import re
from dataclasses import asdict, dataclass
from typing import Any, Callable, Mapping, Sequence


@dataclass(frozen=True)
class FusedSearchResult:
    """Consolidated search outcome after tri-hybrid rank fusion."""

    doc_id: str
    composite_score: float
    rank: int
    lexical_rank: int | None
    dense_rank: int | None
    ast_rank: int | None
    contributing_sources: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["contributing_sources"] = list(self.contributing_sources)
        return d


_CODE_PATTERN = re.compile(
    r"([A-Z][a-z0-9]+[A-Z][a-z0-9]+|[a-z0-9]+_[a-z0-9_]+|"
    r"\b(?:def|class|fn|func|import|return|struct|interface|async|await)\b|"
    r"\.[a-zA-Z]{1,4}\b|::|->)"
)
_CAMEL_BOUNDARY_RE = re.compile(r"([a-z0-9])([A-Z])|([A-Z]+)([A-Z][a-z])")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.+)$", re.MULTILINE)
_CONCEPTUAL_MARKERS = (
    "how", "why", "explain", "architecture", "overview", "what does",
    "describe", "design", "compare", "purpose",
    "jak", "proč", "proc", "vysvětli", "vysvetli", "architektura", "přehled", "prehled",
    "popiš", "popis", "porovnej", "účel", "ucel", "funguje",
)
_CODE_MARKERS = (
    "function", "class", "method", "module", "endpoint", "symbol", "signature", "import",
    "funkce", "třída", "trida", "metoda", "modul", "implementace", "parametr",
)
_DEF_TEMPLATES = (
    "def {t}", "class {t}", "async def {t}", "fn {t}", "func {t}",
    "function {t}", "interface {t}", "struct {t}", "const {t}", "type {t}",
)


def split_identifier_tokens(text: str, *, include_original: bool = True, min_len: int = 2) -> list[str]:
    """Expand snake_case, camelCase, PascalCase, kebab-case and dotted identifiers."""
    out: list[str] = []
    seen: set[str] = set()

    def add(tok: str) -> None:
        key = tok.casefold()
        if len(tok) >= min_len and key not in seen:
            seen.add(key)
            out.append(tok)

    for raw in _TOKEN_RE.findall(str(text)):
        if include_original:
            add(raw)
        normalized = _CAMEL_BOUNDARY_RE.sub(r"\1\3 \2\4", raw)
        parts = re.split(r"[_.\-/:\s]+", normalized)
        for part in parts:
            if part:
                add(part.casefold())
    return out


def classify_query_intent(query: str) -> dict[str, float]:
    """Determine dynamic source weights based on lexical code density vs natural language."""
    from .rag_search_helpers import technical_query_aliases

    lowered = query.lower()
    matches = len(_CODE_PATTERN.findall(query))
    words = query.strip().split()
    total_words = max(1, len(words))

    code_ratio = matches / total_words
    has_code_ext = any(w.endswith((".py", ".ts", ".tsx", ".js", ".jsx", ".rs", ".go", ".cs", ".java", ".cpp", "()")) for w in words)
    has_code_kw = any(m in lowered for m in _CODE_MARKERS)
    has_conceptual = any(q in lowered for q in _CONCEPTUAL_MARKERS)

    if code_ratio > 0.3 or has_code_ext:
        # Code-heavy query: prioritize exact lexical and AST symbol graph
        return {"lexical": 1.4, "ast": 1.5, "dense": 0.6}
    if len(technical_query_aliases(query)) >= 4:
        # Cross-language technical queries need lexical source anchors.
        return {"lexical": 1.6, "ast": 1.0, "dense": 0.9}
    if has_conceptual and not has_code_kw:
        # Conceptual query: prioritize dense embedding semantics
        return {"lexical": 0.7, "ast": 0.8, "dense": 1.6}
    if has_conceptual and has_code_kw:
        # Mixed technical explanation query
        return {"lexical": 1.0, "ast": 1.0, "dense": 1.25}
    # Balanced hybrid
    return {"lexical": 1.0, "ast": 1.0, "dense": 1.0}


def prepare_deterministic_boost(query: str) -> Callable[[str, str], float]:
    """Prepare immutable query features once for one candidate ranking."""
    from .rag_search_helpers import technical_query_aliases

    aliases = technical_query_aliases(query)
    raw_terms = aliases + split_identifier_tokens(query, include_original=True, min_len=2)
    if not raw_terms:
        return lambda _path, _text: 1.0
    query_terms = tuple(t.casefold() for t in raw_terms[:16])
    query_terms = tuple(term for term in query_terms if len(term) >= 3)
    definition_patterns = tuple(
        tuple(template.format(t=term) for template in _DEF_TEMPLATES)
        for term in query_terms
    )
    unique_terms = tuple(dict.fromkeys(query_terms))

    def score(path: str, text: str) -> float:
        lowered_text = str(text).casefold()
        lowered_path = str(path).replace("\\", "/").casefold()
        basename = lowered_path.rsplit("/", 1)[-1]

        boost = 0.0
        # Exact symbol/identifier definition match (capped at one strong bonus + small extra).
        def_hits = 0
        for patterns in definition_patterns:
            if any(pattern in lowered_text for pattern in patterns):
                def_hits += 1
                if def_hits >= 2:
                    break
        if def_hits:
            boost += 0.32 if def_hits == 1 else 0.42

        # File path & basename match.
        path_hits = sum(1 for term in query_terms if term in lowered_path)
        if path_hits:
            if any(term in basename for term in query_terms):
                boost += min(0.22, 0.12 + 0.05 * (path_hits - 1))
            else:
                boost += min(0.14, 0.07 * path_hits)

        # Markdown / section heading match.
        headings = " ".join(m.group(1).casefold() for m in _HEADING_RE.finditer(str(text)[:2000]))
        if headings:
            heading_hits = sum(1 for term in query_terms if term in headings)
            if heading_hits:
                boost += min(0.16, 0.08 + 0.04 * (heading_hits - 1))

        # Multi-term coverage ratio (log-damped).
        if len(unique_terms) >= 2:
            matched = sum(1 for term in unique_terms if term in lowered_text)
            coverage = matched / len(unique_terms)
            if coverage >= 0.5:
                boost += 0.12 * math.log1p(coverage * 2.0) / math.log1p(2.0)

        return min(1.85, 1.0 + boost)

    return score


def compute_deterministic_boost(query: str, path: str, text: str) -> float:
    """Compute a bounded, non-exponential boost for exact symbols, paths, and headings.

    Returns a multiplier in ``[1.0, 1.85]`` so RRF ordering is refined without
    letting repeated short tokens overwhelm strong semantic matches.
    """
    return prepare_deterministic_boost(query)(path, text)

def deduplicate_candidates(
    candidates: Sequence[Mapping[str, Any]],
    limit: int,
    *,
    near_dup_hamming: int = 3,
    query: str | None = None,
) -> list[dict[str, Any]]:
    """Deduplicate ranked candidates; source queries retain distinct content hashes."""
    if query is not None:
        from .retrieval import is_source_context_query

        # A tiny syntactic change can reverse a condition, alter a threshold,
        # or change exception behavior without materially changing SimHash.
        # Source evidence is not interchangeable just because it looks similar.
        if is_source_context_query(query):
            near_dup_hamming = -1
    cap = max(1, int(limit))
    seen_hashes: set[str] = set()
    seen_simhashes: list[int] = []
    out: list[dict[str, Any]] = []
    for item in candidates:
        row = dict(item)
        chash = str(row.get("content_hash") or "")
        if chash and chash in seen_hashes:
            continue
        raw_text = str(row.get("text") or "")
        sh: int | None = None
        if len(raw_text) >= 120 and near_dup_hamming >= 0:
            try:
                from .rag_chunking import _simhash

                sh = _simhash(raw_text)
                if any((sh ^ prev).bit_count() <= near_dup_hamming for prev in seen_simhashes):
                    continue
            except Exception:
                sh = None
        if chash:
            seen_hashes.add(chash)
        if sh is not None:
            seen_simhashes.append(sh)
        out.append(row)
        if len(out) >= cap:
            break
    return out


def reciprocal_rank_fusion(
    lexical_ranking: Sequence[str],
    dense_ranking: Sequence[str],
    ast_ranking: Sequence[str],
    k: int = 60,
    weights: Mapping[str, float] | None = None,
    limit: int = 20,
) -> list[FusedSearchResult]:
    """Fuse 3 ranked lists of document identifiers using weighted RRF."""
    w = dict(weights or {"lexical": 1.0, "ast": 1.0, "dense": 1.0})
    w_lex = float(w.get("lexical", 1.0))
    w_dense = float(w.get("dense", 1.0))
    w_ast = float(w.get("ast", 1.0))

    lex_ranks = {doc: idx + 1 for idx, doc in enumerate(lexical_ranking)}
    dense_ranks = {doc: idx + 1 for idx, doc in enumerate(dense_ranking)}
    ast_ranks = {doc: idx + 1 for idx, doc in enumerate(ast_ranking)}

    all_docs = set(lex_ranks.keys()) | set(dense_ranks.keys()) | set(ast_ranks.keys())
    scores: dict[str, float] = collections.defaultdict(float)
    sources: dict[str, list[str]] = collections.defaultdict(list)

    for doc in all_docs:
        score = 0.0
        if doc in lex_ranks:
            score += w_lex * (1.0 / (k + lex_ranks[doc]))
            sources[doc].append("lexical")
        if doc in dense_ranks:
            score += w_dense * (1.0 / (k + dense_ranks[doc]))
            sources[doc].append("dense")
        if doc in ast_ranks:
            score += w_ast * (1.0 / (k + ast_ranks[doc]))
            sources[doc].append("ast")
        scores[doc] = score

    sorted_docs = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))

    results: list[FusedSearchResult] = []
    for rank_idx, (doc, sc) in enumerate(sorted_docs[:limit]):
        results.append(FusedSearchResult(
            doc_id=doc,
            composite_score=sc,
            rank=rank_idx + 1,
            lexical_rank=lex_ranks.get(doc),
            dense_rank=dense_ranks.get(doc),
            ast_rank=ast_ranks.get(doc),
            contributing_sources=tuple(sources[doc]),
        ))

    return results
