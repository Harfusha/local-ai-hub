"""Retrieval Accuracy Evaluator for Embeddings and Hybrid Retrieval.

Calculates standard Information Retrieval (IR) benchmark metrics:
- Mean Reciprocal Rank (MRR@k)
- Normalized Discounted Cumulative Gain (NDCG@k)
- Hit Rate (Hit@1, Hit@5, Hit@10)

Provides reproducible benchmarking before and after fine-tuning on code triplets.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Mapping, Sequence


@dataclass(frozen=True)
class RetrievalMetrics:
    total_queries: int
    mrr: float
    ndcg: float
    hit_at_1: float
    hit_at_5: float
    hit_at_10: float
    precision_at_k: float | None = None
    recall_at_k: float | None = None
    false_inclusion_count: int | None = None
    false_omission_count: int | None = None
    judged_queries: int = 0


class RetrievalEvaluator:
    """Evaluates ranking models against known ground truth relevant documents."""

    def __init__(self, top_k: int = 10) -> None:
        self.top_k = top_k

    def evaluate(
        self,
        queries: Sequence[str],
        ground_truth: Mapping[str, str],  # query -> true_doc_id
        candidate_pool: Mapping[str, str],  # doc_id -> doc_text
        rank_fn: Callable[[str, list[tuple[str, str]]], list[str]],  # (query, [(id, text)]) -> [ranked_doc_ids]
        relevance_judgments: Mapping[str, Mapping[str, bool]] | None = None,
    ) -> RetrievalMetrics:
        """Evaluate rank_fn across all queries."""
        if not queries:
            return RetrievalMetrics(0, 0.0, 0.0, 0.0, 0.0, 0.0)

        mrr_total = 0.0
        ndcg_total = 0.0
        hit1_count = 0
        hit5_count = 0
        hit10_count = 0
        true_positive_count = false_inclusion_count = false_omission_count = 0
        retrieved_count = relevant_count = judged_queries = 0

        if relevance_judgments is not None:
            if (not isinstance(relevance_judgments, Mapping)
                    or not all(isinstance(query, str) for query in queries)
                    or len(set(queries)) != len(queries)
                    or set(relevance_judgments) != set(queries)):
                raise ValueError("relevance judgments must cover every unique query")
            candidate_ids = set(candidate_pool)
            if any(not isinstance(doc_id, str) for doc_id in candidate_ids):
                raise ValueError("candidate IDs must be strings for relevance judgments")
            for query in queries:
                judgments = relevance_judgments[query]
                if (not isinstance(judgments, Mapping) or set(judgments) != candidate_ids
                        or any(type(label) is not bool for label in judgments.values())):
                    raise ValueError("relevance judgments must cover every candidate with boolean labels")
                true_id = ground_truth.get(query)
                if true_id is not None and judgments.get(true_id) is not True:
                    raise ValueError("legacy ground truth must be relevant in explicit judgments")

        pool_items = list(candidate_pool.items())

        for q in queries:
            true_id = ground_truth.get(q)
            if not true_id and relevance_judgments is None:
                continue

            ranked_ids = rank_fn(q, pool_items)[:self.top_k]
            if relevance_judgments is not None:
                judgments = relevance_judgments[q]
                if (not isinstance(ranked_ids, list)
                        or any(not isinstance(doc_id, str) or doc_id not in candidate_pool for doc_id in ranked_ids)
                        or len(set(ranked_ids)) != len(ranked_ids)):
                    raise ValueError("rank_fn must return unique candidate IDs for judged evaluation")
                relevant_retrieved = sum(judgments[doc_id] for doc_id in ranked_ids)
                true_positive_count += relevant_retrieved
                false_inclusion_count += len(ranked_ids) - relevant_retrieved
                false_omission_count += sum(judgments.values()) - relevant_retrieved
                retrieved_count += len(ranked_ids)
                relevant_count += sum(judgments.values())
                judged_queries += 1

            # Find rank of true_id (1-indexed)
            try:
                rank = ranked_ids.index(true_id) + 1
            except ValueError:
                rank = None

            if rank is not None:
                mrr_total += 1.0 / rank
                # DCG: 1 / log2(rank + 1)
                ndcg_total += 1.0 / math.log2(rank + 1)

                if rank == 1:
                    hit1_count += 1
                if rank <= 5:
                    hit5_count += 1
                if rank <= 10:
                    hit10_count += 1

        n = len(queries)
        return RetrievalMetrics(
            total_queries=n,
            mrr=round(mrr_total / n, 4),
            ndcg=round(ndcg_total / n, 4),
            hit_at_1=round(hit1_count / n, 4),
            hit_at_5=round(hit5_count / n, 4),
            hit_at_10=round(hit10_count / n, 4),
            precision_at_k=(round(true_positive_count / retrieved_count, 4)
                            if relevance_judgments is not None and retrieved_count else
                            (0.0 if relevance_judgments is not None else None)),
            recall_at_k=(round(true_positive_count / relevant_count, 4)
                         if relevance_judgments is not None and relevant_count else None),
            false_inclusion_count=false_inclusion_count if relevance_judgments is not None else None,
            false_omission_count=false_omission_count if relevance_judgments is not None else None,
            judged_queries=judged_queries,
        )
