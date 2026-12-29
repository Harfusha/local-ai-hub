from local_ai_hub.repo_knowledge import query_declared_knowledge


def _rule(record_id, paths, *, reviewed=False):
    return {
        "record": {
            "kind": "business_rule",
            "id": record_id,
            "payload": {
                "title": "Business logic",
                "statement": "Business logic rule",
                "layer": "interpretation",
            },
            "provenance": {"origin_kind": "human_review" if reviewed else "deterministic"},
            "evidence": [{"path": path} for path in paths],
            "relations": [],
        },
        "freshness": "matching_sources",
    }


def test_business_overview_prefers_project_sources_without_hiding_tooling():
    catalog = {
        "project_id": "test",
        "complete": False,
        "issues": [],
        "records": [
            _rule("a-tooling", [".local-ai-hub-superpowers/skills/example/helper.js"]),
            _rule("z-project", ["src/orders.py"]),
        ],
    }
    result = query_declared_knowledge(catalog, "business logic", limit=8)
    assert [item["record"]["id"] for item in result["records"]] == ["z-project", "a-tooling"]


def test_business_overview_keeps_reviewed_tooling_authority():
    catalog = {
        "project_id": "test",
        "complete": False,
        "issues": [],
        "records": [
            _rule("a-project", ["src/orders.py"]),
            _rule("z-reviewed", [".local-ai-hub-superpowers/skills/example/helper.js"], reviewed=True),
        ],
    }
    result = query_declared_knowledge(catalog, "business logic", limit=8)
    assert [item["record"]["id"] for item in result["records"]] == ["z-reviewed", "a-project"]


def test_business_overview_prefers_current_over_stale_reviewed():
    stale = _rule("a-reviewed", ["src/old.py"], reviewed=True)
    stale["freshness"] = "stale"
    catalog = {"project_id": "test", "complete": False, "issues": [],
               "records": [stale, _rule("z-project", ["src/orders.py"])]}
    result = query_declared_knowledge(catalog, "business logic", limit=8)
    assert [item["record"]["id"] for item in result["records"]] == ["z-project", "a-reviewed"]


def test_overview_checks_pinned_dependency_before_reporting_freshness(monkeypatch, tmp_path):
    import copy

    from local_ai_hub import repo_knowledge as knowledge, repository_scope
    from local_ai_hub.repo_knowledge_graph import project_dependency_freshness

    root = _rule("a-root", ["src/orders.py"])
    target = _rule("z-target", ["src/payment.py"])
    root["record"]["evidence"][0]["content_digest"] = "a"
    target["record"]["evidence"][0]["content_digest"] = "b"
    root["record"]["relations"] = [
        {"type": "depends_on", "target_kind": "business_rule", "target_id": "z-target",
         "target_revision": "target-revision"}
    ]
    root.update(revision="root-revision", freshness="unknown")
    target.update(revision="target-revision", freshness="unknown")

    class Store:
        root = tmp_path

        def __init__(self, _root):
            pass

        def read_epoch(self):
            return "epoch"

        def require_read_epoch(self, _epoch):
            pass

        def manifest(self):
            return {"project_id": "test"}, "manifest-revision"

        def catalog(self, *, verify_sources):
            rows, issues = project_dependency_freshness(copy.deepcopy([root, target]))
            return {"project_id": "test", "complete": True, "issues": [], "records": rows,
                    "graph_issues": issues, "checkout_revisions": {}}

        def get(self, kind, record_id, **_kwargs):
            return copy.deepcopy(root if record_id == "a-root" else target)

    monkeypatch.setattr(knowledge, "RepoKnowledgeStore", Store)
    monkeypatch.setattr(repository_scope, "authorized_repository_root", lambda *_args: str(tmp_path))
    monkeypatch.setattr(knowledge.EvidenceStore, "portable_source_status", lambda *_args, **_kwargs: "matching_file")
    result = knowledge.query_repository_knowledge({}, {"root": str(tmp_path), "query": "business logic", "limit": 1})
    assert result["success"]
    assert result["records"][0]["freshness"] == "matching_sources"
