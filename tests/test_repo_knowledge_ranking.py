"""Keep managed agent tooling discoverable without crowding out the product."""

import hashlib
import json

import pytest

from local_ai_hub.repo_knowledge import RepoKnowledgeStore, query_declared_knowledge, query_repository_knowledge


def _entry(kind, name, *paths, freshness="matching_sources"):
    return {
        "freshness": freshness,
        "record": {
            "kind": kind, "id": name, "relations": [],
            "payload": {"title": name, "statement": "Business logic"},
            "evidence": [{"path": path} for path in paths],
        },
    }


@pytest.mark.parametrize("query", ["business logic", "obchodní logika"])
def test_product_precedes_managed_tooling_across_kinds(query):
    helper = _entry("process", "websocket", r".local-ai-hub-superpowers\skills\helper.js")
    rule = _entry("business_rule", "invoice", "src/orders.py")
    mixed = _entry("entity", "customer", ".local-ai-hub-tools/ref.md", "src/customer.py")
    stale = _entry("feature", "old", "src/old.py", freshness="stale")
    catalog = {"project_id": "orders", "complete": True, "issues": [],
               "records": [helper, stale, mixed, rule]}
    first = query_declared_knowledge(catalog, query, limit=2)
    assert first["records"] == [rule, mixed]
    assert first["truncated"] and first["match_count"] == 4
    assert query_declared_knowledge(catalog, query)["records"] == [rule, mixed, helper, stale]
    assert query_declared_knowledge(catalog, "websocket", limit=1)["records"] == [helper]


def test_overview_with_explicit_tooling_filename_keeps_target_first():
    app = _entry("process", "checkout", "src/orders.py")
    helper = _entry("business_rule", "websocket", ".local-ai-hub-superpowers/skills/helper.js")
    catalog = {"project_id": "orders", "complete": True, "issues": [], "records": [app, helper]}
    result = query_declared_knowledge(catalog, "business logic of helper.js", limit=1)
    assert result["records"] == [helper]
    assert query_declared_knowledge(catalog, "helper.js", limit=1)["records"] == [helper]
    assert query_declared_knowledge(catalog, "business logic of other.js")["records"] == []


def test_service_checks_freshness_and_continues_named_lookup(tmp_path, monkeypatch):
    folder = tmp_path / ".local-ai-hub"
    rules = folder / "knowledge" / "rules"
    rules.mkdir(parents=True)
    identity = {"schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"}
    (folder / "project.json").write_text(json.dumps({**identity, "mode": "shared"}), encoding="utf-8")
    for name, path in (("a-old", "old.py"), ("b-new", "current.py"),
                       ("c-helper", ".local-ai-hub-superpowers/skills/helper.js")):
        source = tmp_path / path
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(b"paid = True\n")
        rule = {
            **identity, "kind": "business_rule", "id": name, "relations": [],
            "payload": {"title": name, "statement": "Paid orders", "layer": "intended"},
            "provenance": {"origin_kind": "manual"},
            "evidence": [{"schema_version": 1, "path": path, "start_line": 1, "end_line": 1,
                          "content_digest": hashlib.sha256(source.read_bytes()).hexdigest()}],
        }
        (rules / f"{name}.json").write_text(json.dumps(rule), encoding="utf-8")
    (tmp_path / "old.py").write_bytes(b"paid = False\n")

    def query(text):
        return query_repository_knowledge({"allowed_roots": [str(tmp_path)]},
                                          {"root": str(tmp_path), "query": text, "limit": 1})

    overview = query("business logic")
    assert overview["success"] and overview["truncated"]
    assert overview["records"][0]["record"]["id"] == "b-new"
    assert overview["records"][0]["freshness"] == "matching_sources"

    original = RepoKnowledgeStore.catalog

    def incomplete(self, **kwargs):
        catalog = original(self, **kwargs)
        catalog["records"] = [row for row in catalog["records"] if row["record"]["id"] != "c-helper"]
        catalog["complete"] = False
        catalog["issues"] = [{"kind": "business_rule", "code": "inventory_limit"}]
        return catalog

    monkeypatch.setattr(RepoKnowledgeStore, "catalog", incomplete)
    result = query("business logic of helper.js")
    assert result["success"] and not result["complete"] and result["degraded"]
    assert result["records"][0]["record"]["id"] == "c-helper"
    assert result["records"][0]["freshness"] == "matching_sources"
    assert result["issues"] == [{"kind": "business_rule", "code": "inventory_limit"}]
    plain = query("helper.js")
    assert plain["records"][0]["record"]["id"] == "c-helper"
