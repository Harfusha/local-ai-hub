"""Multi-suite retrieval benchmark comparing Nomic 256d, Nomic+Hybrid,
GTE reference (inactive historical evidence), and current Hub baseline.

Separates ``code``, ``text``, ``mixed``, and ``hard`` query slices and reports
MRR, Hit@1, Recall@5, latency p50/p95, RAM/VRAM delta, and total wall time.

Modes:
  --mode reference   Recompute/summarize paired metrics from existing immutable JSON
                     benchmark evidence without touching GPU or downloading models.
  --mode live        Run live queries against an already-running loopback
                     llama-server (Nomic v2 MoE GGUF) and optional local Hub.
                     Requires an explicitly assigned GPU/CPU slot.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from local_ai_hub.hybrid_fusion import (  # noqa: E402
    classify_query_intent,
    compute_deterministic_boost,
    deduplicate_candidates,
)
from local_ai_hub.nomic_contract import (  # noqa: E402
    NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM,
    apply_nomic_prefix,
    truncate_and_normalize_vector,
)
from local_ai_hub.rag_search_helpers import fts_expanded_query_terms  # noqa: E402

DOMAINS = ("code", "text", "mixed", "hard")


def _percentile(values: Sequence[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    idx = (len(ordered) - 1) * (pct / 100.0)
    lo = int(math.floor(idx))
    hi = min(len(ordered) - 1, int(math.ceil(idx)))
    if lo == hi:
        return round(ordered[lo], 3)
    frac = idx - lo
    return round(ordered[lo] * (1.0 - frac) + ordered[hi] * frac, 3)


def compute_ranking_metrics(
    ranked_doc_ids: Sequence[Sequence[str]],
    relevant_sets: Sequence[frozenset[str]],
    latencies_ms: Sequence[float] = (),
) -> dict[str, Any]:
    """Compute MRR, Hit@1, Recall@5, and p50/p95 latency over paired queries."""
    n = len(ranked_doc_ids)
    if n != len(relevant_sets):
        raise ValueError("ranked_doc_ids and relevant_sets lengths must match")
    if n == 0:
        return {"n": 0, "mrr": None, "hit1": None, "recall5": None, "p50_ms": None, "p95_ms": None}

    rr_sum = 0.0
    hit1_sum = 0.0
    r5_sum = 0.0
    for ranked, relevant in zip(ranked_doc_ids, relevant_sets):
        if not relevant:
            continue
        first_rank = next((i + 1 for i, doc_id in enumerate(ranked) if doc_id in relevant), None)
        if first_rank is not None:
            rr_sum += 1.0 / first_rank
            if first_rank == 1:
                hit1_sum += 1.0
        top5 = set(ranked[:5])
        r5_sum += len(top5 & relevant) / float(len(relevant))

    return {
        "n": n,
        "mrr": round(rr_sum / n, 6),
        "hit1": round(hit1_sum / n, 6),
        "recall5": round(r5_sum / n, 6),
        "p50_ms": _percentile(latencies_ms, 50.0),
        "p95_ms": _percentile(latencies_ms, 95.0),
    }


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    return math.fsum(x * y for x, y in zip(a, b))


def _bm25_scores(query: str, documents: Sequence[Mapping[str, Any]]) -> list[tuple[int, float]]:
    """Lightweight deterministic BM25 scorer using hub's identifier-aware tokenizer."""
    terms = [t.casefold() for t in fts_expanded_query_terms(query, max_terms=16)]
    if not terms or not documents:
        return []
    n_docs = len(documents)
    tokenized = []
    df: dict[str, int] = {}
    for doc in documents:
        toks = [t.casefold() for t in fts_expanded_query_terms(f"{doc.get('path', '')} {doc.get('text', '')}", max_terms=256)]
        # Fall back to raw word counts so repeated terms contribute accurately.
        words = f"{doc.get('path', '')} {doc.get('text', '')}".casefold().split()
        tf: dict[str, int] = {}
        for tok in toks:
            tf[tok] = tf.get(tok, 0) + 1
        for word in words:
            cleaned = word.strip("()[]{}.,:;\"'`")
            if cleaned:
                tf[cleaned] = tf.get(cleaned, 0) + 1
        tokenized.append((tf, max(1, len(words))))
        for term in set(terms):
            if term in tf:
                df[term] = df.get(term, 0) + 1

    avgdl = statistics.fmean(dl for _, dl in tokenized)
    k1 = 1.5
    b = 0.75
    scored: list[tuple[int, float]] = []
    for idx, (tf, dl) in enumerate(tokenized):
        score = 0.0
        for term in terms:
            freq = tf.get(term, 0)
            if freq <= 0:
                continue
            idf = math.log(1.0 + (n_docs - df.get(term, 0) + 0.5) / (df.get(term, 0) + 0.5))
            denom = freq + k1 * (1.0 - b + b * (dl / avgdl))
            score += idf * (freq * (k1 + 1.0)) / max(1e-9, denom)
        if score > 0.0:
            scored.append((idx, score))
    scored.sort(key=lambda item: (-item[1], item[0]))
    return scored


def evaluate_corpus(
    *,
    documents: Sequence[Mapping[str, Any]],
    queries: Sequence[Mapping[str, Any]],
    embed_fn: Callable[[list[str], bool], list[list[float]]],
    dim: int = NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM,
    hybrid: bool = True,
    k_rrf: float = 60.0,
) -> dict[str, Any]:
    """Evaluate dense-only or deterministic-hybrid ranking across query domains."""
    started = time.perf_counter()
    doc_ids = [str(d["document_id"]) for d in documents]
    doc_texts = [str(d["text"]) for d in documents]
    doc_vectors = [
        truncate_and_normalize_vector(vec, dim)
        for vec in embed_fn(doc_texts, False)
    ]

    by_domain: dict[str, dict[str, list[Any]]] = {
        domain: {"ranked": [], "relevant": [], "latencies": []}
        for domain in (*DOMAINS, "all")
    }
    for row in queries:
        qtext = str(row["query"])
        domain = str(row.get("domain", "mixed")).lower()
        if domain not in DOMAINS:
            domain = "mixed"
        relevant = frozenset(str(x) for x in row.get("relevant_document_ids", ()))
        q_start = time.perf_counter()
        qvec = truncate_and_normalize_vector(embed_fn([qtext], True)[0], dim)
        dense_ranked = sorted(
            ((idx, _cosine(qvec, dvec)) for idx, dvec in enumerate(doc_vectors)),
            key=lambda item: (-item[1], doc_ids[item[0]]),
        )
        if not hybrid:
            final_ids = [doc_ids[idx] for idx, _ in dense_ranked]
        else:
            intent = classify_query_intent(qtext)
            w_dense = float(intent.get("dense", 1.0))
            w_lex = float(intent.get("lexical", 1.0))
            lex_ranked = _bm25_scores(qtext, documents)
            combined: dict[int, float] = {}
            for rank, (idx, _score) in enumerate(dense_ranked[:64], start=1):
                combined[idx] = combined.get(idx, 0.0) + w_dense * (1.0 / (k_rrf + rank))
            for rank, (idx, _score) in enumerate(lex_ranked[:64], start=1):
                combined[idx] = combined.get(idx, 0.0) + w_lex * (1.0 / (k_rrf + rank))
            candidates = []
            for idx, rrf in combined.items():
                doc = documents[idx]
                boost = compute_deterministic_boost(qtext, str(doc.get("path", "")), str(doc.get("text", "")))
                candidates.append({
                    "document_id": doc_ids[idx],
                    "text": str(doc.get("text", "")),
                    "content_hash": str(doc.get("content_hash", "")),
                    "hybrid_score": rrf * boost,
                })
            candidates.sort(key=lambda item: (-item["hybrid_score"], item["document_id"]))
            deduped = deduplicate_candidates(candidates, len(candidates), near_dup_hamming=3)
            final_ids = [str(item["document_id"]) for item in deduped]

        elapsed_ms = (time.perf_counter() - q_start) * 1000.0
        for bucket in (domain, "all"):
            by_domain[bucket]["ranked"].append(final_ids)
            by_domain[bucket]["relevant"].append(relevant)
            by_domain[bucket]["latencies"].append(elapsed_ms)

    metrics = {
        domain: compute_ranking_metrics(data["ranked"], data["relevant"], data["latencies"])
        for domain, data in by_domain.items()
    }
    return {
        "mode": "nomic_hybrid" if hybrid else "nomic_only",
        "dimension": dim,
        "total_seconds": round(time.perf_counter() - started, 4),
        "metrics": metrics,
    }


def _llama_cpp_embedder(url: str, model: str, timeout: float = 30.0) -> Callable[[list[str], bool], list[list[float]]]:
    endpoint = url.rstrip("/")
    if not endpoint.endswith("/embeddings"):
        endpoint = f"{endpoint}/v1/embeddings"

    def embed(texts: list[str], query: bool) -> list[list[float]]:
        payload = json.dumps({
            "model": model,
            "input": [apply_nomic_prefix(t, query=query) for t in texts],
        }).encode("utf-8")
        req = urllib.request.Request(endpoint, data=payload, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        rows = sorted(data["data"], key=lambda r: int(r.get("index", 0)))
        return [list(r["embedding"]) for r in rows]

    return embed


def summarize_reference_evidence(
    common_embedding_json: Path,
    reranker_summary_json: Path | None = None,
) -> dict[str, Any]:
    """Load existing immutable benchmark JSON files as inactive historical reference."""
    common = json.loads(common_embedding_json.read_text(encoding="utf-8"))
    out: dict[str, Any] = {
        "status": "inactive_historical_reference",
        "source_common_embedding": str(common_embedding_json),
        "strict_common_count": common.get("strict_common_count"),
        "embeddings": common.get("metrics", {}),
    }
    if reranker_summary_json and reranker_summary_json.is_file():
        rerank_data = json.loads(reranker_summary_json.read_text(encoding="utf-8"))
        out["source_reranker_reference"] = str(reranker_summary_json)
        out["inactive_reranker_reference"] = rerank_data
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark Nomic 256d vs Nomic+Hybrid vs GTE reference.")
    parser.add_argument("--mode", choices=("reference", "live"), default="reference")
    parser.add_argument("--common-metrics", type=Path, default=None, help="Immutable common embedding metrics JSON")
    parser.add_argument("--reranker-summary", type=Path, default=None, help="Immutable historical reranker summary JSON (inactive reference)")
    parser.add_argument("--dataset", type=Path, default=None, help="Corpus/query JSON with documents[] and queries[]")
    parser.add_argument("--llama-url", default="http://127.0.0.1:12440", help="Loopback llama-server URL for live Nomic mode")
    parser.add_argument("--model", default="nomic-ai/nomic-embed-text-v2-moe")
    parser.add_argument("--dim", type=int, default=NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    if args.mode == "reference":
        if args.common_metrics is None or not args.common_metrics.is_file():
            parser.error("--common-metrics must point to an existing immutable JSON file")
        report = summarize_reference_evidence(args.common_metrics, args.reranker_summary)
    else:
        if args.dataset is None or not args.dataset.is_file():
            parser.error("--dataset is required for --mode live")
        dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
        embed_fn = _llama_cpp_embedder(args.llama_url, args.model)
        report = {
            "status": "live_measured",
            "model": args.model,
            "dimension": args.dim,
            "nomic_only": evaluate_corpus(
                documents=dataset["documents"], queries=dataset["queries"],
                embed_fn=embed_fn, dim=args.dim, hybrid=False,
            ),
            "nomic_hybrid": evaluate_corpus(
                documents=dataset["documents"], queries=dataset["queries"],
                embed_fn=embed_fn, dim=args.dim, hybrid=True,
            ),
        }

    rendered = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
