from urllib.parse import parse_qs, urlsplit

import pytest

from tools.desktop_project_pages import PROJECT_PAGE_SIZE, desktop_project_pages


class Pages:
    def __init__(self, change=False):
        self.calls = []
        self.change = change

    def get(self, path, **options):
        query = parse_qs(urlsplit(path).query)
        self.calls.append(query)
        offset = int(query["offset"][0])
        rows = [{"root": f"/repo/{i}", "status": "queued"} for i in range(offset, min(offset + PROJECT_PAGE_SIZE, 101))]
        known = min(len(rows), max(0, 100 - offset))
        return {
            "success": True, "scope": "all_projects", "offset": offset,
            "inventory_revision": ("b" if offset and self.change else "a") * 64,
            "total_projects": 101, "next_offset": offset + len(rows) if offset + len(rows) < 101 else None,
            "projects": rows, "status_counts": {"queued": len(rows)},
            "queue_summary": {"scope": "page", "registered_projects": len(rows)},
            "activity_snapshot": {"state": "unknown", "executing_projects": None},
            "content_ready_projects": 0, "empty_projects": 0, "metadata_only_aliases": 0,
            "registered_content_summary": {
                "scope": "page", "registered_projects": len(rows), "checkout_candidates": len(rows),
                "metadata_only_projects": 0, "missing_projects": 0, "uninspectable_projects": 0,
                "configured_phases_complete": 0, "inventory_known_empty": 0,
                "inventory_known_nonempty": known,
                "inventory_unknown": len(rows) - known,
                "observed_inventory_projects": known,
                "observed_inventory_files": known * 2 if known else None,
            },
        }


def test_desktop_does_not_sum_timestamps_or_claim_simultaneous_activity():
    class ActivityPages(Pages):
        def get(self, path, **options):
            page = super().get(path, **options)
            page["activity_snapshot"] = {
                "state": "observed", "sampled_at": 100 + page["offset"],
                "executing_projects": 1, "reserved_projects": 0,
            }
            return page

    result = desktop_project_pages(ActivityPages())
    assert result["activity_snapshot"] == {
        "state": "unknown", "sampled_at": None, "executing_projects": None, "reserved_projects": None,
    }


def test_desktop_rejects_inconsistent_global_registration_counts():
    class InconsistentPages(Pages):
        def get(self, path, **options):
            page = super().get(path, **options)
            invalid = 1 if page["offset"] == 0 else 2
            page.update(registered_count=page["total_projects"] + invalid, invalid_count=invalid)
            return page

    with pytest.raises(RuntimeError, match="Project inventory changed"):
        desktop_project_pages(InconsistentPages())


def test_desktop_assembles_revision_bound_pages():
    client = Pages()
    result = desktop_project_pages(client)
    assert len(result["projects"]) == 101
    assert result["status_counts"] == {"queued": 101}
    assert result["queue_summary"] == {"scope": "all_registered", "registered_projects": 101}
    assert result["activity_snapshot"]["executing_projects"] is None
    content = result["registered_content_summary"]
    assert content["scope"] == "all_registered"
    assert content["registered_projects"] == content["checkout_candidates"] == 101
    assert content["inventory_known_nonempty"] == content["observed_inventory_projects"] == 100
    assert content["inventory_unknown"] == 1
    assert content["observed_inventory_files"] == 200
    assert content["content_ready_projects"] is None
    assert client.calls[1]["revision"] == ["a" * 64]


def test_desktop_preserves_unknown_content_and_rejects_incomplete_counts():
    class UnknownPages(Pages):
        def get(self, path, **options):
            page = super().get(path, **options)
            summary = page["registered_content_summary"]
            summary.update(inventory_known_nonempty=0, inventory_unknown=summary["checkout_candidates"],
                           observed_inventory_projects=0, observed_inventory_files=None)
            return page

    result = desktop_project_pages(UnknownPages())["registered_content_summary"]
    assert result["inventory_unknown"] == 101
    assert result["observed_inventory_files"] is None

    class InvalidPages(UnknownPages):
        def get(self, path, **options):
            page = super().get(path, **options)
            page["registered_content_summary"]["observed_inventory_projects"] = 1
            return page

    with pytest.raises(RuntimeError, match="Invalid registered content summary"):
        desktop_project_pages(InvalidPages())


def test_desktop_derives_missing_status_summary_only_from_observed_rows():
    class MissingSummary(Pages):
        def get(self, path, **options):
            page = super().get(path, **options)
            del page["status_counts"]
            return page

    assert desktop_project_pages(MissingSummary())["status_counts"] == {"queued": 101}

    class MissingState(MissingSummary):
        def get(self, path, **options):
            page = super().get(path, **options)
            del page["projects"][0]["status"]
            return page

    with pytest.raises(RuntimeError, match="Project status counts unavailable"):
        desktop_project_pages(MissingState())


@pytest.mark.parametrize("confirmed_refusal", [False, True])
def test_desktop_discards_partial_pages_only_for_confirmed_refusal(confirmed_refusal):
    failure = {
        "success": False, "terminal": True, "retryable": False,
        "request_not_sent": True, "outcome_unknown": False,
        "connection_refused": confirmed_refusal,
    }

    class InterruptedPages(Pages):
        def get(self, path, **options):
            page = super().get(path, **options)
            return failure if page["offset"] else page

    if confirmed_refusal:
        assert desktop_project_pages(InterruptedPages()) == failure
    else:
        with pytest.raises(RuntimeError):
            desktop_project_pages(InterruptedPages())


def test_desktop_rejects_changed_inventory_without_partial_result():
    with pytest.raises(RuntimeError, match="inventory_changed"):
        desktop_project_pages(Pages(change=True))
