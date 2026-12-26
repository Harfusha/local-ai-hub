from copy import deepcopy

from local_ai_hub import business_inventory_pages as pages


def record(name, revision, targets=(), freshness="matching_sources"):
    return {"record": {"kind": "business_rule", "id": name, "relations": [
        {"type": "depends_on", "target_kind": "business_rule", "target_id": target,
         "target_revision": pin} for target, pin in targets]},
        "revision": revision, "freshness": freshness}


class Store:
    def __init__(self, rows, drift=None):
        self.rows = {("business_rule", row["record"]["id"]): row for row in rows}
        self.drift = drift

    def get(self, kind, name, *, verify_sources, **kwargs):
        if (kind, name) not in self.rows:
            raise FileNotFoundError(name)
        row = deepcopy(self.rows[kind, name])
        if not verify_sources and name == self.drift:
            row["revision"] = "changed"
        return row


def test_paged_dependencies_propagate_source_and_revision_drift():
    a = record("a", "1", [("b", "2")])
    b = record("b", "2", [("c", "3")])
    c = record("c", "3", freshness="stale")
    result, _ = pages._verify_page_dependencies(Store([a, b, c]), [a])
    assert result[0]["dependency_status"] == "stale"
    result, issues = pages._verify_page_dependencies(Store([a, b, record("c", "4")]), [a])
    assert result[0]["dependency_status"] == "stale"
    assert issues[0]["code"] == "dependency_revision_changed"


def test_paged_dependencies_missing_bounded_or_changed_stay_unknown(monkeypatch):
    a = record("a", "1", [("b", "2")])
    b = record("b", "2", [("c", "3")])
    c = record("c", "3")
    result, _ = pages._verify_page_dependencies(Store([a]), [a])
    assert result[0]["dependency_status"] == "unknown"
    result, _ = pages._verify_page_dependencies(Store([a, b, c], drift="b"), [a])
    assert result[0]["dependency_status"] == "unknown"
    monkeypatch.setattr(pages, "_MAX_DEPENDENCY_NODES", 2)
    result, _ = pages._verify_page_dependencies(Store([a, b, c]), [a])
    assert result[0]["dependency_status"] == "unknown"


def test_paged_dependencies_matching_and_cyclic():
    a = record("a", "1", [("b", "2")])
    b = record("b", "2", [("a", "1")])
    result, issues = pages._verify_page_dependencies(Store([a, b]), [a])
    assert result[0]["dependency_status"] == "matching_sources"
    assert not issues
