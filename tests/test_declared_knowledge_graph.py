import pytest

from local_ai_hub.repo_knowledge import query_declared_knowledge
from local_ai_hub.repo_knowledge_graph import traverse_declared_graph


def row(name, relations=()):
    return {"record": {"kind": "business_rule", "id": name, "relations": list(relations)},
            "revision": name * 64, "freshness": "matching_sources"}


def edge(target, revision=None):
    return {"type": "depends_on", "target_kind": "business_rule", "target_id": target,
            **({"target_revision": revision} if revision else {})}


def catalog():
    return {"project_id": "project", "complete": True, "issues": [], "records": [
        row("a", [edge("b", "b" * 64), edge("missing")]),
        row("b", [edge("a", "c" * 64)]),
        row("c", [edge("b")]),
        row("unrelated"),
    ]}


def test_graph_traverses_reverse_edges_cycles_and_pin_status():
    records, graph = traverse_declared_graph(catalog(), "business_rule", "a", node_limit=8)
    assert [item["record"]["id"] for item in records] == ["a", "b", "c"]
    assert [item["depth"] for item in graph["nodes"]] == [0, 1, 2]
    assert {item["target_status"] for item in graph["edges"]} == {
        "matching_revision", "revision_changed", "missing_target", "unpinned"}
    assert not graph["truncated"]


def test_missing_target_is_unobserved_when_catalog_is_incomplete():
    data = catalog()
    data["complete"] = False
    _, graph = traverse_declared_graph(data, "business_rule", "a", node_limit=8)
    target = next(edge for edge in graph["edges"] if edge["target"]["id"] == "missing")
    assert target["target_status"] == "unobserved_target"
    assert not graph["catalog_complete"]


def test_graph_query_respects_budget_and_missing_root():
    result = query_declared_knowledge(catalog(), "graph: business_rule/a", limit=1)
    assert result["query_mode"] == "record_graph"
    assert result["graph"]["truncated"]
    assert len(result["records"]) == 1
    missing = query_declared_knowledge(catalog(), "graph: business_rule/absent", limit=4)
    assert not missing["graph"]["root_found"]
    assert missing["records"] == []
    with pytest.raises(ValueError):
        query_declared_knowledge(catalog(), "graph: unknown/a", limit=4)


def test_graph_depth_is_bounded():
    _, graph = traverse_declared_graph(catalog(), "business_rule", "a", node_limit=8, max_depth=1)
    assert len(graph["nodes"]) == 2
    assert graph["truncated"]
    with pytest.raises(ValueError):
        traverse_declared_graph(catalog(), "business_rule", "a", node_limit=8, max_depth=6)


def test_graph_recognizes_uniform_checkout_line_ending_revision():
    data = catalog()
    data["checkout_revisions"] = {"business_rule/b": "d" * 64}
    data["records"][0]["record"]["relations"][0]["target_revision"] = "d" * 64
    _, graph = traverse_declared_graph(data, "business_rule", "a", node_limit=8)
    assert any(edge["target_status"] == "matching_revision" and edge["target"]["id"] == "b"
               for edge in graph["edges"])
