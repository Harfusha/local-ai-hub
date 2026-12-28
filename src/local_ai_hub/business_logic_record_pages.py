"""Stable, bounded browsing of declared project business records."""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

_PAGE = re.compile(
    r"(?:business logic records page|stránka záznamů obchodní logiky|stranka zaznamu obchodni logiky) "
    r"([0-9]{1,8})(?: ([a-f0-9]{64}))?", re.IGNORECASE,
)
_PREFIXES = ("business logic records page", "stránka záznamů obchodní logiky", "stranka zaznamu obchodni logiky")
OVERVIEW_KINDS = ("process", "business_rule", "entity", "feature", "integration", "requirement", "observation")


def active_business_catalog(catalog: Mapping[str, Any]) -> Mapping[str, Any]:
    """Hide only pristine generated Markdown rules exactly replaced by smaller rules.

    Records remain in the repository and remain accessible by graph and history.
    A partial publication, human edit, or reference keeps the original visible.
    """
    if not catalog.get("complete"):
        return catalog
    from .repo_knowledge_discovery import _BUSINESS_RULE_GENERATOR, _generation_digest

    prefix = ("Unreviewed business-rule interpretation; verify against behavior: "
              "Documented requirement, verify runtime behavior: ")
    candidates = []
    referenced: set[tuple[str, str]] = set()
    for item in catalog["records"]:
        record = item["record"]
        referenced.update((ref["target_kind"], ref["target_id"]) for ref in record.get("relations", []))
        provenance = record.get("provenance", {})
        evidence = record.get("evidence", [])
        statement = record["payload"].get("statement", "")
        if (record["kind"] != "business_rule" or item.get("freshness") != "matching_sources"
                or provenance.get("generator") != _BUSINESS_RULE_GENERATOR
                or provenance.get("origin_kind") != "deterministic" or "review_ref" in provenance
                or not provenance.get("generated_digest")
                or provenance["generated_digest"] != _generation_digest(record)
                or len(evidence) != 1 or not statement.startswith(prefix)):
            continue
        ref = evidence[0]
        if not ref["path"].lower().endswith((".md", ".markdown")):
            continue
        candidates.append((record["id"], (ref["path"], ref["content_digest"]),
                           ref["start_line"], ref["end_line"], statement[len(prefix):]))

    by_start: dict[tuple[Any, int], list[Any]] = {}
    for candidate in candidates:
        by_start.setdefault((candidate[1], candidate[2]), []).append(candidate)
    replaced = set()
    for record_id, source, start, end, statement in candidates:
        if ("business_rule", record_id) in referenced or start == end:
            continue
        position = start
        parts: list[str] = []
        while position <= end and len(parts) < 16:
            choices = [c for c in by_start.get((source, position), [])
                       if c[0] != record_id and c[3] <= end and (c[2] > start or c[3] < end)]
            if not choices:
                break
            shortest_end = min(c[3] for c in choices)
            choices = [c for c in choices if c[3] == shortest_end]
            if len(choices) != 1:
                break
            child = choices[0]
            parts.append(child[4])
            position = child[3] + 1
        if position == end + 1 and len(parts) >= 2 and " ".join(parts) == statement:
            replaced.add(record_id)
    if not replaced:
        return catalog
    return {**catalog, "records": [item for item in catalog["records"]
            if not (item["record"]["kind"] == "business_rule" and item["record"]["id"] in replaced)]}


def is_business_record(record: Mapping[str, Any]) -> bool:
    kind = record.get("kind")
    return kind in OVERVIEW_KINDS and (
        kind != "observation" or record.get("payload", {}).get("domain") == "business_logic"
    )


def business_record_page_target(query: str) -> tuple[int, str | None] | None:
    stripped = query.strip()
    match = _PAGE.fullmatch(stripped)
    if not match:
        if stripped.casefold().startswith(_PREFIXES):
            raise ValueError("Invalid business record page")
        return None
    offset, revision = int(match[1]), match[2]
    if offset and not revision:
        raise ValueError("A catalog revision is required after the first page")
    return offset, revision.lower() if revision else None


def business_record_page(
    catalog: Mapping[str, Any], offset: int, expected_revision: str | None, limit: int,
) -> dict[str, Any]:
    from .repo_knowledge import _digest_value

    def rank(item: Mapping[str, Any]) -> tuple[Any, ...]:
        record = item["record"]
        provenance = record["provenance"]
        reviewed = provenance.get("origin_kind") == "human_review" or bool(provenance.get("review_ref"))
        return (not reviewed, record["payload"].get("layer") == "interpretation", record["id"])

    groups = [sorted((item for item in catalog["records"] if item["record"]["kind"] == kind
                      and is_business_record(item["record"])), key=rank)
              for kind in OVERVIEW_KINDS]
    ordered = [group[index] for index in range(max(map(len, groups), default=0))
               for group in groups if index < len(group)]
    revision = _digest_value([catalog["project_id"], [
        [item["record"]["kind"], item["record"]["id"], item["revision"]] for item in ordered
    ]])
    total = len(ordered)
    status = ("catalog_changed" if expected_revision and revision != expected_revision else
              "out_of_range" if offset > total else
              "inventory_incomplete" if catalog.get("complete") is not True else "available")

    def query(position: int) -> str:
        return f"business logic records page {position} {revision}"

    browsable = status in {"available", "inventory_incomplete"}
    selected = ordered[offset:offset + limit] if browsable else []
    end = offset + len(selected)
    page = {"status": status, "offset": offset, "total": total, "total_is_complete": catalog.get("complete") is True,
            "catalog_revision": revision,
            "restart_query": "business logic records page 0",
            "next_query": query(end) if browsable and end < total else None,
            "previous_query": query(max(0, offset - limit)) if browsable and offset else None}
    return {"project_id": catalog["project_id"], "complete": catalog["complete"],
            "issues": catalog["issues"], "graph_issues": catalog.get("graph_issues", []),
            "match_count": total, "direct_match_count": total, "records": selected,
            "truncated": status != "available" or end < total,
            "answer_status": "declarations_only", "query_mode": "business_logic_record_page",
            "business_logic_record_page": page}
