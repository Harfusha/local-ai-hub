from copy import deepcopy
from hashlib import sha256

import pytest

from local_ai_hub.repo_knowledge import RepoPlanConflictError

from local_ai_hub import business_inventory_pages as pages


def record(name, revision, targets=()):
    return {"record": {"kind": "business_rule", "id": name, "relations": [
        {"type": "depends_on", "target_kind": "business_rule", "target_id": target,
         "target_revision": pin} for target, pin in targets]},
        "revision": revision, "freshness": "unknown"}


class Store:
    def __init__(self, root, rows, drift=None):
        self.root = root
        self.reads = {}
        for row in rows:
            source = root / (row["record"]["id"] + ".txt")
            source.write_bytes(b"business rule\n")
            row["record"]["evidence"] = [{
                "schema_version": 1, "path": source.name,
                "content_digest": sha256(source.read_bytes()).hexdigest(),
                "start_line": 1, "end_line": 1,
            }]
        self.rows = {("business_rule", row["record"]["id"]): row for row in rows}
        self.drift = drift

    def read_epoch(self):
        return "stable"

    def require_read_epoch(self, epoch):
        if self.read_epoch() != epoch:
            raise RepoPlanConflictError("Knowledge publication changed during read")

    def get(self, kind, name, *, verify_sources, _checkout_revisions=None):
        assert verify_sources is False
        self.reads[name] = self.reads.get(name, 0) + 1
        if (kind, name) not in self.rows:
            raise FileNotFoundError(name)
        row = deepcopy(self.rows[kind, name])
        if name == self.drift and self.reads[name] > 1:
            row["revision"] = "changed"
        return row


def test_paged_dependencies_propagate_source_and_revision_drift(tmp_path):
    a = record("a", "1", [("b", "2")])
    b = record("b", "2", [("c", "3")])
    c = record("c", "3")
    store = Store(tmp_path, [a, b, c])
    (tmp_path / "c.txt").write_bytes(b"changed rule\n")
    result, _ = pages._verify_page_dependencies(store, [a])
    assert result[0]["dependency_status"] == "stale"
    result, issues = pages._verify_page_dependencies(Store(tmp_path, [a, b, record("c", "4")]), [a])
    assert result[0]["dependency_status"] == "stale"
    assert issues[0]["code"] == "dependency_revision_changed"


def test_paged_dependencies_missing_bounded_or_changed_stay_unknown(tmp_path, monkeypatch):
    a = record("a", "1", [("b", "2")])
    b = record("b", "2", [("c", "3")])
    c = record("c", "3")
    result, _ = pages._verify_page_dependencies(Store(tmp_path, [a]), [a])
    assert result[0]["dependency_status"] == "unknown"
    result, _ = pages._verify_page_dependencies(Store(tmp_path, [a, b, c], drift="b"), [a])
    assert result[0]["dependency_status"] == "unknown"
    monkeypatch.setattr(pages, "_MAX_DEPENDENCY_NODES", 2)
    result, issues = pages._verify_page_dependencies(Store(tmp_path, [a, b, c]), [a])
    assert result[0]["dependency_status"] == "unknown"
    assert issues[0]["code"] == "dependency_verification_limit"


def test_paged_dependencies_matching_and_cyclic(tmp_path):
    a = record("a", "1", [("b", "2")])
    b = record("b", "2", [("a", "1")])
    result, issues = pages._verify_page_dependencies(Store(tmp_path, [a, b]), [a])
    assert result[0]["dependency_status"] == "matching_sources"
    assert not issues


def test_paged_dependencies_reject_epoch_drift_before_caching(tmp_path, monkeypatch):
    a = record("a", "1", [("b", "2")])
    store = Store(tmp_path, [a, record("b", "2")])
    epochs = iter(("before", "after"))
    monkeypatch.setattr(store, "read_epoch", lambda: next(epochs))
    source_checks = {}
    with pytest.raises(RepoPlanConflictError, match="publication changed"):
        pages._verify_page_dependencies(store, [a], source_checks=source_checks)
    assert source_checks == {}
