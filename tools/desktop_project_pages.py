"""Read a complete, revision-consistent desktop project inventory."""
from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlencode

from local_ai_hub.preprocess_project_page import validate_preprocess_projects_page

# Keep each status query within the server's bounded read deadline.
PROJECT_PAGE_SIZE = 8


def desktop_project_pages(client: Any) -> dict[str, Any]:
    deadline = time.monotonic() + 15.0
    offset, revision = 0, None
    pages = []
    roots: set[str] = set()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("Project inventory deadline exceeded.")
        query = {"page": 1, "offset": offset, "limit": PROJECT_PAGE_SIZE}
        if revision is not None:
            query["revision"] = revision
        raw = client.get("/api/preprocess/projects?" + urlencode(query),
                         timeout=remaining, requires_heavy_work=False)
        if isinstance(raw, dict) and raw.get("success") is False:
            # A confirmed pre-dispatch refusal can occur between pages.
            # Discard all accumulated pages so the caller can read one complete
            # local snapshot. Other failures must not authorize fallback.
            unsent_transport = (raw.get("request_not_sent") is True
                                and raw.get("outcome_unknown") is False
                                and raw.get("terminal") is True and raw.get("retryable") is False
                                and (raw.get("connection_refused") is True
                                     or (raw.get("status_code") == 503 and raw.get("error")
                                         == "read request unavailable after bounded transport recovery")))
            if not pages or unsent_transport:
                return raw
        page = validate_preprocess_projects_page(raw, offset, PROJECT_PAGE_SIZE, revision)
        if page.get("success") is not True:
            raise RuntimeError(str(page.get("error_code") or page.get("error") or "Project inventory unavailable"))
        if pages:
            first = pages[0]
            global_fields = ("total_projects", "registered_count", "invalid_count", "revision_scope")
            if any((key in page, page.get(key)) != (key in first, first.get(key)) for key in global_fields):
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
        counts = page.get("status_counts")
        if counts is None and "status_counts" not in page:
            # Older or incomplete pages may omit the summary. Derive only
            # from explicit row states, never present an empty count as fact.
            counts = {}
            for row in page["projects"]:
                state = row.get("status")
                if not isinstance(state, str) or not state:
                    raise RuntimeError("Project status counts unavailable.")
                counts[state] = counts.get(state, 0) + 1
        if not isinstance(counts, dict) or any(type(count) is not int or count < 0 for count in counts.values()):
            raise RuntimeError("Invalid project status counts.")
        for key, count in counts.items():
            result["status_counts"][key] = result["status_counts"].get(key, 0) + count
    queues = [page.get("queue_summary", {}) for page in pages]
    if not all(isinstance(queue, dict) for queue in queues):
        raise RuntimeError("Invalid project queue summary.")
    queue = dict(queues[0])
    count_keys = ("registered_projects", "queued_projects", "running_slots", "waiting_projects",
                  "waiting_indicator_projects", "paused_projects", "error_projects",
                  "retry_cooldown_projects", "recheck_scheduled_projects")
    for key in count_keys:
        if key in queue:
            values = [item.get(key) for item in queues]
            queue[key] = sum(values) if all(type(value) is int and value >= 0 for value in values) else None
    queue["scope"] = "all_registered"
    result["queue_summary"] = queue
    result["activity_snapshot"] = pages[0].get("activity_snapshot", {})
    if any(page.get("status_read_complete") is False for page in pages):
        result["status_read_complete"] = False
    summaries = [page.get("registered_content_summary") for page in pages]
    measured = [(page, summary) for page, summary in zip(pages, summaries) if summary is not None]
    if measured:
        # A server timeout can return known registrations with unknown statuses
        # and no measured content summary. Do not lose that inventory or promote
        # measurements from the remaining pages to a global total.
        if (any(summary is None and page.get("status_read_complete") is not False
                for page, summary in zip(pages, summaries))
                or not all(isinstance(summary, dict) and summary.get("scope") == "page"
                           for _, summary in measured)):
            raise RuntimeError("Invalid registered content summary.")
        count_keys = (
            "registered_projects", "checkout_candidates", "metadata_only_projects",
            "missing_projects", "uninspectable_projects", "configured_phases_complete",
            "inventory_known_empty", "inventory_known_nonempty", "inventory_unknown",
            "observed_inventory_projects",
        )
        if any(type(summary.get(key)) is not int or summary[key] < 0
               for _, summary in measured for key in count_keys):
            raise RuntimeError("Invalid registered content summary.")
        observed = [summary.get("observed_inventory_files") for _, summary in measured]
        if any((value is not None and (type(value) is not int or value < 0))
               or (summary["observed_inventory_projects"] > 0 and value is None)
               or summary["registered_projects"] != len(page["projects"])
               for (page, summary), value in zip(measured, observed)):
            raise RuntimeError("Invalid registered content summary.")
        if len(measured) != len(pages):
            result.pop("registered_content_summary", None)
        else:
            combined = {**summaries[0], "scope": "all_registered"}
            for key in count_keys:
                combined[key] = sum(summary[key] for summary in summaries)
            combined["observed_inventory_files"] = (
                sum(value for value in observed if value is not None)
                if combined["observed_inventory_projects"] or not combined["checkout_candidates"] else None
            )
            # Page-local measurements cannot establish global source/card coverage.
            combined.update(source_index_current_files=None, linked_current_card_files=None,
                            content_ready_projects=None, content_coverage_state="not_measured")
            result["registered_content_summary"] = combined
    for key in ("content_ready_projects", "empty_projects", "metadata_only_aliases"):
        values = [page.get(key) for page in pages]
        result[key] = sum(values) if all(type(value) is int for value in values) else None
    if len(pages) > 1:
        # Page-local rates and timestamps cannot establish one global measurement.
        result["ingestion_reuse_rate"] = None
        result["snapshot_at"] = None
        # Separate requests cannot establish one simultaneous scheduler snapshot.
        result["activity_snapshot"] = {
            "state": "unknown", "sampled_at": None, "executing_projects": None, "reserved_projects": None,
        }
    result.update(scope="all_projects", summary_scope="assembled", offset=0, next_offset=None)
    return result
