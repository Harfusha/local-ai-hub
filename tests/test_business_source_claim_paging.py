from copy import deepcopy

from local_ai_hub.http_routes_post import attach_project_business_logic_draft
from local_ai_hub.mcp_response_compact import _shorter_business_pages


class SourceCatalog:
    def __init__(self):
        self.draft = {
            "epistemic_class": "llm_draft", "status": "generated_draft",
            "rules": [{"statement": f"Rule {i}", "evidence_ids": [str(i)]} for i in range(5)],
            "evidence": [{"id": str(i), "quote": f"Source {i}"} for i in range(5)],
        }
        self.revision = "a" * 64

    def project_business_logic_source_page(self, root, page, expected_revision=None):
        assert page == 2
        if expected_revision and expected_revision != self.revision:
            return {"status": "catalog_changed", "catalog_revision": self.revision,
                    "restart_query": "business logic source page 0", "business_logic": None}
        return {"status": "source_page", "page": page, "path": "src/rules.py",
                "catalog_revision": self.revision, "business_logic": deepcopy(self.draft)}


def query(catalog, command):
    result = {"success": True, "query_mode": "business_logic_overview"}
    return attach_project_business_logic_draft("/project", command, result, catalog, limit=2)[
        "business_logic_source_page"
    ]


def test_source_claims_page_preserves_citations_and_rejects_changed_draft(monkeypatch):
    monkeypatch.setattr("local_ai_hub.preprocess_cards._refresh_project_business_logic_freshness",
                        lambda root, draft: draft)
    catalog = SourceCatalog()
    first = query(catalog, f"business logic source page 2 {catalog.revision}")["business_logic"]
    assert [r["statement"] for r in first["rules"]] == ["Rule 0", "Rule 1"]
    second = query(catalog, first["next_query"])["business_logic"]
    assert [r["statement"] for r in second["rules"]] == ["Rule 2", "Rule 3"]
    assert [e["id"] for e in second["evidence"]] == ["2", "3"]
    third = query(catalog, second["next_query"])["business_logic"]
    assert [r["statement"] for r in third["rules"]] == ["Rule 4"]
    assert "next_query" not in third
    catalog.draft["rules"][0]["statement"] = "Changed"
    assert query(catalog, first["next_query"])["status"] == "draft_changed"
    catalog.revision = "b" * 64
    assert query(catalog, first["next_query"])["status"] == "catalog_changed"


def test_wire_reduction_keeps_source_identity_and_cursor(monkeypatch):
    monkeypatch.setattr("local_ai_hub.preprocess_cards._refresh_project_business_logic_freshness",
                        lambda root, draft: draft)
    catalog = SourceCatalog()
    first = query(catalog, f"business logic source page 2 {catalog.revision}")["business_logic"]
    reduced = list(_shorter_business_pages(first))[-1]
    assert reduced["claim_page"]["count"] == 1
    following = query(catalog, reduced["next_query"])["business_logic"]
    assert following["rules"][0]["statement"] == "Rule 1"
    assert following["claim_page"]["source_page"] == 2
