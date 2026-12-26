"""Read a complete, revision-consistent desktop project inventory."""
from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlencode

from local_ai_hub.preprocess_project_page import validate_preprocess_projects_page


def desktop_project_pages(client: Any) -> dict[str, Any]:
    deadline = time.monotonic() + 15.0
    offset, revision = 0, None
    pages = []
    roots: set[str] = set()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("Project inventory deadline exceeded.")
        query = {"page": 1, "offset": offset, "limit": 100}
        if revision is not None:
            query["revision"] = revision
        raw = client.get("/api/preprocess/projects?" + urlencode(query),
                         timeout=remaining, requires_heavy_work=False)
        # Only the first request can establish a safe offline fallback.
        if not pages and isinstance(raw, dict) and raw.get("success") is False:
            return raw
        page = validate_preprocess_projects_page(raw, offset, 100, revision)
        if page.get("success") is not True:
            raise RuntimeError(str(page.get("error_code") or page.get("error") or "Project inventory unavailable"))
        if pages and page["total_projects"] != pages[0]["total_projects"]:
            raise RuntimeError("Project inventory changed.")
        for row in page["projects"]:
            if row["root"] in roots:
                raise RuntimeError("Duplicate project in inventory.")
            roots.add(row["root"])
        pages.append(page)
        revision = page["inventory_revision"]
        offset = page.get("next_offset")
        if offset is None:
            break
    result = dict(pages[0])
    result["projects"] = [row for page in pages for row in page["projects"]]
    result["status_counts"] = {}
    for page in pages:
        counts = page.get("status_counts", {})
        if not isinstance(counts, dict) or any(type(count) is not int or count < 0 for count in counts.values()):
            raise RuntimeError("Invalid project status counts.")
        for key, count in counts.items():
            result["status_counts"][key] = result["status_counts"].get(key, 0) + count
    for field in ("queue_summary", "activity_snapshot"):
        summaries = [page.get(field, {}) for page in pages]
        merged = dict(summaries[0])
        for key, value in merged.items():
            if type(value) is int or (field == "activity_snapshot" and key in ("executing_projects", "reserved_projects")):
                values = [summary.get(key) for summary in summaries]
                merged[key] = sum(values) if all(type(item) is int for item in values) else None
        result[field] = merged
    result["queue_summary"]["scope"] = "all_registered"
    for key in ("content_ready_projects", "empty_projects", "metadata_only_aliases"):
        values = [page.get(key) for page in pages]
        result[key] = sum(values) if all(type(value) is int for value in values) else None
    if len(pages) > 1:
        # Page-local rates and timestamps cannot establish one global measurement.
        result["ingestion_reuse_rate"] = None
        result["snapshot_at"] = None
        result["activity_snapshot"]["sampled_at"] = None
        if any(page.get("activity_snapshot", {}).get("state") != "observed" for page in pages):
            result["activity_snapshot"].update(state="unknown", executing_projects=None, reserved_projects=None)
    result.update(scope="all_projects", summary_scope="assembled", offset=0, next_offset=None)
    return result
