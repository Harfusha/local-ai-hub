"""Normalize retained retrieval captures without treating their order as gold."""
from __future__ import annotations

import hashlib
import unicodedata
from collections.abc import Mapping
from typing import Any


def embedding_capture_input(sample: Mapping[str, Any]) -> dict[str, Any]:
    captured = sample.get("input")
    if not isinstance(captured, Mapping):
        raise ValueError("embedding capture input must be an object")
    contract = sample.get("contract_version")
    if not isinstance(contract, str) or not contract.strip():
        raise ValueError("embedding capture contract required")
    if contract == "legacy-retrieval-triplet-v2":
        provenance = sample.get("provenance")
        if (not isinstance(provenance, Mapping) or provenance.get("source") != "legacy-retrieval-triplets"
                or type(provenance.get("source_schema_version")) is not int
                or provenance["source_schema_version"] != 2
                or type(provenance.get("source_sha256")) is not str
                or len(provenance["source_sha256"]) != 64
                or any(c not in "0123456789abcdef" for c in provenance["source_sha256"])):
            raise ValueError("legacy triplet provenance required")
        if set(captured) != {"query", "positive", "negative"}:
            raise ValueError("invalid legacy triplet fields")
        query = captured["query"]
        texts = [captured["positive"], captured["negative"]]
        if any(type(value) is not str or not value.strip() for value in [query, *texts]):
            raise ValueError("legacy triplet needs nonempty texts")
        normalized = [" ".join(unicodedata.normalize("NFKC", text).split()).casefold() for text in texts]
        if normalized[0] == normalized[1]:
            raise ValueError("legacy triplet documents must be distinct")
        # Content hashes provide stable IDs and order without revealing the
        # historical positive/negative assignment to the teacher.
        candidates = sorted((hashlib.sha256(text.encode("utf-8")).hexdigest(), text) for text in texts)
        return {"query": query, "candidate_ids": [identity for identity, _ in candidates],
                "candidate_texts": [text for _, text in candidates], "contract_version": contract}
    ids, texts, query = captured.get("candidate_ids"), captured.get("candidate_texts"), captured.get("query")
    if (type(query) is not str or not query.strip() or not isinstance(ids, list)
            or not 2 <= len(ids) <= 16 or not isinstance(texts, list) or len(texts) != len(ids)
            or any(type(v) is not str or not v.strip() for v in [*ids, *texts])
            or len(set(ids)) != len(ids)):
        raise ValueError("embedding capture needs aligned candidate IDs and texts")
    return {"query": query, "candidate_ids": ids, "candidate_texts": texts, "contract_version": contract}
