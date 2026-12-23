"""Extractive answers over the source-checked records selected for a query."""
from __future__ import annotations

from typing import Any, Mapping, Sequence


def build_grounded_answer(records: Sequence[Mapping[str, Any]], *, selection_complete: bool) -> dict[str, Any]:
    """Keep declarations attributable and expose contradictions within the selection.

    This projection never infers runtime behavior or supplies uncited statements.
    """
    domain_kinds = {"business_rule", "process", "entity", "feature", "integration", "requirement"}
    eligible = [item for item in records
                if item.get("record", {}).get("kind") in domain_kinds
                if item.get("freshness") == "matching_sources"
                and item.get("source_checks_complete") is True
                and ("source_assertion" not in item or item["source_assertion"].get("status") == "matches")
                and item.get("record", {}).get("evidence")]
    values: dict[str, set[bool]] = {}
    for item in eligible:
        payload = item["record"]["payload"]
        if "claim_key" in payload and type(payload.get("claim_value")) is bool:
            values.setdefault(payload["claim_key"], set()).add(payload["claim_value"])
    conflicts = {key for key, observed in values.items() if len(observed) > 1}
    statements = []
    for item in eligible:
        record = item["record"]
        payload = record["payload"]
        if payload.get("claim_key") in conflicts:
            continue
        statements.append({
            "kind": record["kind"], "id": record["id"], "revision": item["revision"],
            "title": payload["title"], "statement": payload["statement"],
            "layer": payload["layer"], "origin_kind": record["provenance"]["origin_kind"],
            "sources": record["evidence"],
        })
    return {
        "mode": "extractive_declarations", "statements": statements,
        "conflicting_claim_keys": sorted(conflicts),
        "omitted_record_count": len(records) - len(statements),
        "selection_complete": selection_complete,
        "runtime_verified": False,
    }
