from urllib.parse import parse_qs, urlsplit

import pytest

from tools.desktop_project_pages import desktop_project_pages


class Pages:
    def __init__(self, change=False):
        self.calls = []
        self.change = change

    def get(self, path, **options):
        query = parse_qs(urlsplit(path).query)
        self.calls.append(query)
        offset = int(query["offset"][0])
        rows = [{"root": f"/repo/{i}"} for i in range(offset, min(offset + 100, 101))]
        return {
            "success": True, "scope": "all_projects", "offset": offset,
            "inventory_revision": ("b" if offset and self.change else "a") * 64,
            "total_projects": 101, "next_offset": 100 if not offset else None,
            "projects": rows, "status_counts": {"queued": len(rows)},
            "queue_summary": {"scope": "page", "registered_projects": len(rows)},
            "activity_snapshot": {"state": "unknown", "executing_projects": None},
            "content_ready_projects": 0, "empty_projects": 0, "metadata_only_aliases": 0,
        }


def test_desktop_assembles_revision_bound_pages():
    client = Pages()
    result = desktop_project_pages(client)
    assert len(result["projects"]) == 101
    assert result["status_counts"] == {"queued": 101}
    assert result["queue_summary"] == {"scope": "all_registered", "registered_projects": 101}
    assert result["activity_snapshot"]["executing_projects"] is None
    assert client.calls[1]["revision"] == ["a" * 64]


def test_desktop_rejects_changed_inventory_without_partial_result():
    with pytest.raises(RuntimeError, match="inventory_changed"):
        desktop_project_pages(Pages(change=True))
