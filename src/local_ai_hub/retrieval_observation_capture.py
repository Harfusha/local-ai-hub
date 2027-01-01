"""Consent-scoped, unlabeled retrieval observations for the shared teacher queue."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any


def stage_retrieval_observation(rag: Any, collector: Any, root: str | Path, workspace: str,
                                query: str, candidates: list[dict], *, index_revision: Any) -> bool:
    """Queue only current, authorized source chunks. Retrieval ranks are not labels."""
    from .laya_training_collector import _canonical_personal_root, _redact_sensitive, _safe_capture_query
    from .retrieval_candidates import _retrieval_training_group_identity, digest

    if collector is None or not collector.retrieval_capture_enabled:
        return False
    canonical = _canonical_personal_root(root)
    if canonical not in collector.personal_roots or not _safe_capture_query(query):
        return False
    if not 2 <= len(candidates) <= 16:
        return False
    select_store = getattr(rag, "store_for_workspace", None)
    store = select_store(workspace) if callable(select_store) else rag
    rows, indices = store._capture_retrieval_bindings(collector, canonical, workspace, candidates)
    bound = {row[0]: row for row in rows}
    ids, texts, seen_texts = [], [], set()
    for index in indices:
        candidate = candidates[index]
        path, text = candidate.get("path"), candidate.get("text")
        chunk, chunk_hash = candidate.get("chunk_no"), candidate.get("content_hash")
        if (path not in bound or type(text) is not str or not text.strip()
                or len(text.encode("utf-8")) > 8192 or "\x00" in text
                or _redact_sensitive(text) != text or re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", text)
                or type(chunk) is not int or chunk < 0 or type(chunk_hash) is not str
                or not re.fullmatch(r"[0-9a-f]{40,64}", chunk_hash)):
            continue
        normalized = " ".join(text.casefold().split())
        if normalized in seen_texts:
            continue
        seen_texts.add(normalized)
        document_id = digest([canonical, path, bound[path][3], chunk, chunk_hash, text])
        ids.append(document_id)
        texts.append(text)
    if len(ids) < 2:
        return False
    try:
        group_id, group_id_scheme = _retrieval_training_group_identity(canonical)
    except (OSError, ValueError):
        return False
    sample = {
        "task_types": ["embedding"], "role": "embedding_retrieval",
        "contract_version": "nomic-retrieval-observation-v1",
        "group_id": group_id,
        "input": {"query": query, "candidate_ids": ids, "candidate_texts": texts},
        "provenance": {"source": "authorized-local-rag", "repository_sha256": group_id,
                       "group_id_scheme": group_id_scheme,
                       "index_revision_sha256": digest(index_revision) if index_revision is not None else None,
                       "candidate_order": "retrieval_observed_not_judged"},
    }
    return collector._queue_shared_embedding(sample)
