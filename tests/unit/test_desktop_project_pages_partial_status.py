"""A bounded partial Projects page must not hide verified registrations."""

from urllib.parse import parse_qs, urlsplit
import unittest

from tools.desktop_project_pages import PROJECT_PAGE_SIZE, desktop_project_pages


class Pages:
    total = PROJECT_PAGE_SIZE + 1

    def __init__(self, *, partial=(), missing=(), malformed=()):
        self.partial = set(partial)
        self.missing = set(missing)
        self.malformed = set(malformed)
        self.calls = []

    def get(self, path, **options):
        parts = urlsplit(path)
        assert parts.path == "/api/preprocess/projects"
        query = parse_qs(parts.query)
        self.calls.append(query)
        assert options["requires_heavy_work"] is False
        assert query["page"] == ["1"]
        assert query["limit"] == [str(PROJECT_PAGE_SIZE)]
        offset = int(query["offset"][0])
        if offset:
            assert query["revision"] == ["a" * 64]
        roots = [f"/synthetic/{i}" for i in range(offset, min(offset + PROJECT_PAGE_SIZE, self.total))]
        end = offset + len(roots)
        page = {
            "success": True, "scope": "all_projects", "summary_scope": "page",
            "offset": offset, "inventory_revision": "a" * 64,
            "revision_scope": "authorized_registered_roots",
            "total_projects": self.total, "registered_count": self.total, "invalid_count": 0,
            "next_offset": end if end < self.total else None,
        }
        if offset in self.partial:
            # Exact server status timeout shape: registration is still observed.
            page.update(
                status_read_complete=False,
                projects=[{"root": root, "status": "unknown", "status_read_complete": False}
                          for root in roots],
                status_counts={"unknown": len(roots)}, queue_summary={"scope": "page"},
                activity_snapshot={"state": "unknown"},
            )
            return page
        page.update(
            projects=[{"root": root, "status": "queued"} for root in roots],
            status_counts={"queued": len(roots)},
            queue_summary={"scope": "page", "registered_projects": len(roots)},
            activity_snapshot={"state": "unknown"},
            content_ready_projects=0, empty_projects=0, metadata_only_aliases=0,
        )
        if offset not in self.missing:
            n = len(roots)
            page["registered_content_summary"] = {
                "scope": "page", "registered_projects": n, "checkout_candidates": n,
                "metadata_only_projects": 0, "missing_projects": 0, "uninspectable_projects": 0,
                "configured_phases_complete": 0, "inventory_known_empty": 0,
                "inventory_known_nonempty": n, "inventory_unknown": 0,
                "observed_inventory_projects": n, "observed_inventory_files": 2 * n,
            }
            if offset in self.malformed:
                page["registered_content_summary"]["registered_projects"] = n + 1
        return page


class DesktopPartialProjectsPageTests(unittest.TestCase):
    def assert_partial(self, offsets, expected_counts):
        client = Pages(partial=offsets)
        result = desktop_project_pages(client)
        self.assertEqual([row["root"] for row in result["projects"]],
                         [f"/synthetic/{i}" for i in range(Pages.total)])
        self.assertEqual(result["status_counts"], expected_counts)
        self.assertIs(result["status_read_complete"], False)
        self.assertNotIn("registered_content_summary", result)
        self.assertIsNone(result["content_ready_projects"])
        self.assertIsNone(result["empty_projects"])
        self.assertEqual(result["activity_snapshot"]["state"], "unknown")
        self.assertIsNone(result["activity_snapshot"]["executing_projects"])
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(client.calls[1]["revision"], ["a" * 64])

    def test_partial_last_page_preserves_inventory_and_withholds_summary(self):
        self.assert_partial((PROJECT_PAGE_SIZE,), {"queued": PROJECT_PAGE_SIZE, "unknown": 1})

    def test_partial_first_page_preserves_inventory_and_withholds_summary(self):
        self.assert_partial((0,), {"unknown": PROJECT_PAGE_SIZE, "queued": 1})

    def test_all_partial_pages_remain_an_explicit_unknown_status_inventory(self):
        self.assert_partial((0, PROJECT_PAGE_SIZE), {"unknown": Pages.total})

    def test_complete_pages_retain_the_existing_aggregate(self):
        result = desktop_project_pages(Pages())
        content = result["registered_content_summary"]
        self.assertEqual(result["status_counts"], {"queued": Pages.total})
        self.assertNotIn("status_read_complete", result)
        self.assertEqual(content["scope"], "all_registered")
        self.assertEqual(content["registered_projects"], Pages.total)
        self.assertEqual(content["observed_inventory_files"], 2 * Pages.total)
        self.assertEqual(content["content_coverage_state"], "not_measured")

    def test_missing_summary_on_unmarked_page_is_still_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "Invalid registered content summary"):
            desktop_project_pages(Pages(missing=(PROJECT_PAGE_SIZE,)))

    def test_corrupt_measured_summary_is_still_rejected_when_other_page_is_partial(self):
        with self.assertRaisesRegex(RuntimeError, "Invalid registered content summary"):
            desktop_project_pages(Pages(partial=(PROJECT_PAGE_SIZE,), malformed=(0,)))


if __name__ == "__main__":
    unittest.main()
