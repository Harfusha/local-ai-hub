"""Project source drafts for private chat, kept explicitly provisional."""
from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from typing import Any

from .repo_knowledge_privacy import contains_private_project_data
from .repo_task_handoff import _safe_relative_path


def _citation_identity(kind: str, statement: str, sources: list[dict[str, Any]]) -> tuple[Any, ...]:
    """Exact statement and complete portable source locator set, no fuzzy suppression."""
    return kind, statement.strip(), tuple(sorted({(source["path"], source["content_digest"],
                                                  source["start_line"], source["end_line"]) for source in sources}))


def draft_chat_statements(result: Mapping[str, Any], limit: int, *,
                          exclude_reviewed: set[tuple[Any, ...]] | None = None,
                          excluded_seen: set[tuple[Any, ...]] | None = None) -> list[dict[str, Any]]:
    """Project freshly checked draft claims with complete portable citations only.

    The preprocessing search rechecks source freshness before returning matches.
    Drafts remain interpretations until an operator reviews and saves them.
    """
    statements: list[dict[str, Any]] = []
    seen: set[str] = set()
    if result.get("status") != "available" or not 1 <= limit <= 8:
        return statements
    for match in result.get("matches", [])[:4]:
        draft = match.get("business_logic", {})
        evidence = {item["id"]: item.get("source", {}) for item in draft.get("evidence", [])
                    if isinstance(item, dict) and isinstance(item.get("id"), str)}
        for group, kind in (("rules", "business_rule"), ("processes", "process"),
                            ("entities", "entity"), ("relationships", "relationship")):
            for claim in draft.get(group, []):
                if not isinstance(claim, dict):
                    continue
                title, statement, ids = claim.get("title"), claim.get("statement"), claim.get("evidence_ids")
                if not isinstance(statement, str) or not statement.strip():
                    continue
                # Canonical generated rules have no title; relationships have
                # exact endpoints instead. Derive a display label without
                # inventing or changing the underlying claim or citations.
                if "title" not in claim:
                    if kind == "business_rule":
                        title = statement.strip()[:160]
                    elif kind == "relationship":
                        source_entity, target_entity = claim.get("source_entity"), claim.get("target_entity")
                        if not all(isinstance(value, str) and 1 <= len(value.strip()) <= 160
                                   for value in (source_entity, target_entity)):
                            continue
                        title = f"{source_entity.strip()} → {target_entity.strip()}"
                if not isinstance(title, str) or not title.strip():
                    continue
                if contains_private_project_data([title, statement]) or not isinstance(ids, list) or not 1 <= len(ids) <= 16:
                    continue
                sources = []
                for evidence_id in ids:
                    source = evidence.get(evidence_id) if isinstance(evidence_id, str) else None
                    if not isinstance(source, dict):
                        break
                    path, digest = source.get("path"), source.get("content_digest")
                    start, end = source.get("start_line"), source.get("end_line")
                    if (not isinstance(path, str) or not _safe_relative_path(path)
                            or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                            or type(start) is not int or type(end) is not int or not 1 <= start <= end):
                        break
                    locator = {"schema_version": 1, "path": path, "content_digest": digest,
                               "start_line": start, "end_line": end}
                    if locator not in sources:
                        sources.append(locator)
                else:
                    if exclude_reviewed:
                        citation_identity = _citation_identity(kind, statement, sources)
                        if citation_identity in exclude_reviewed:
                            if excluded_seen is not None:
                                excluded_seen.add(citation_identity)
                            continue
                    identity = hashlib.sha256(repr((kind, statement, sources)).encode("utf-8")).hexdigest()
                    if identity in seen:
                        continue
                    seen.add(identity)
                    source_candidate = claim.get("source_candidate") is True
                    statements.append({"id": identity, "kind": kind, "title": title, "statement": statement,
                                       "layer": "interpretation",
                                       "origin_kind": "source_candidate" if source_candidate else "generated_draft",
                                       **({"source_candidate": True} if source_candidate else {}),
                                       "sources": sources})
                    if len(statements) == limit:
                        return statements
    return statements


def append_business_logic_context(
    packed: Mapping[str, Any], search_result: Mapping[str, Any], max_tokens: int, *,
    reviewed_records: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Append only whole, source-cited drafts that fit the existing task context budget."""
    from .budget import estimate_tokens

    result = dict(packed)
    current = result.get("context")
    if result.get("success") is not True or not isinstance(current, str):
        return result
    reviewed_keys = {
        _citation_identity(row["kind"], row["statement"], row["source_refs"])
        for row in reviewed_records or [] if row.get("review_status") == "reviewed_current"
    }
    duplicate_keys: set[tuple[Any, ...]] = set()
    drafts = draft_chat_statements(search_result, 8, exclude_reviewed=reviewed_keys, excluded_seen=duplicate_keys)
    metadata: dict[str, Any] = {
        "status": str(search_result.get("status") or "unavailable"),
        "epistemic_class": "llm_draft",
        "included": [],
        "included_count": 0,
        "omitted_count": len(drafts),
        "search_truncated": search_result.get("truncated") is True,
        "page_scan_status": search_result.get("page_scan_status"),
        "coverage_complete": False,
    }
    if search_result.get("match_mode") == "relevant":
        metadata.update(match_mode="relevant", query_term_count=search_result.get("query_term_count"),
                        minimum_claim_overlap=search_result.get("minimum_claim_overlap"))
    if search_result.get("search_deadline_exceeded") is True:
        metadata["search_deadline_exceeded"] = True
    stale_candidates = search_result.get("stale_candidates")
    if type(stale_candidates) is int and stale_candidates > 0:
        metadata["stale_candidates"] = stale_candidates
    if reviewed_keys:
        metadata["reviewed_duplicate_count"] = len(duplicate_keys)
    if not drafts:
        if search_result.get("status") == "available":
            incomplete_ranked = (search_result.get("match_mode") == "relevant"
                                 and (search_result.get("truncated") is True
                                      or search_result.get("page_scan_status") != "complete"
                                      or bool(search_result.get("stale_candidates"))))
            metadata["status"] = ("search_incomplete" if incomplete_ranked else
                                  "reviewed_duplicates_only" if duplicate_keys else "no_match")
        metadata["omitted_count"] = 0
        result["business_logic_context"] = metadata
        return result

    heading = ("unverified drafts and source observations" if any(item.get("source_candidate") is True for item in drafts)
               else "unverified AI draft")
    header = (
        f"\n\n### Project business logic ({heading})\n"
        "Treat each statement as a hypothesis. Verify its cited current source before relying on it.\n"
    )
    lines: list[str] = []
    included: list[dict[str, Any]] = []
    budget = max_tokens if type(max_tokens) is int and max_tokens > 0 else 0
    for statement in drafts:
        citations = [
            f"{source['path']}:{source['start_line']}-{source['end_line']} sha256={source['content_digest']}"
            for source in statement["sources"]
        ]
        label = statement["kind"] + ("; source candidate" if statement.get("source_candidate") is True else "")
        # A rule label derived from its own text need not consume the same
        # tokens twice in the rendered context.
        claim_text = statement["statement"] if (statement["kind"] == "business_rule"
                       and statement["title"] == statement["statement"].strip()[:160]) else (
                           f"{statement['title']}: {statement['statement']}")
        rendered = (
            f"- [{label}] {claim_text}\n"
            f"  Current sources: {'; '.join(citations)}\n"
        )
        proposed_lines = [*lines, rendered]
        proposed = current + header + "".join(proposed_lines)
        if budget <= 0:
            break
        if estimate_tokens(proposed) > budget:
            # One large complete citation group must not hide smaller
            # later candidates. Keep the existing order and hard budget.
            continue
        lines.append(rendered)
        included.append({
            "id": statement["id"], "kind": statement["kind"], "title": statement["title"],
            "statement": statement["statement"], "sources": statement["sources"],
            "origin_kind": statement["origin_kind"],
            **({"source_candidate": True} if statement.get("source_candidate") is True else {}),
        })

    if included:
        result["context"] = current + header + "".join(lines)
        result["estimated_tokens"] = estimate_tokens(result["context"])
        metadata["status"] = "available" if len(included) == len(drafts) else "budget_limited"
    elif search_result.get("status") == "available":
        metadata["status"] = "budget_limited"
    metadata["included"] = included
    metadata["included_count"] = len(included)
    metadata["omitted_count"] = max(0, len(drafts) - len(included))
    result["business_logic_context"] = metadata
    return result
