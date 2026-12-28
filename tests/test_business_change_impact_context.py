"""Reviewed source drift is visible to an active task without stale statements."""
from copy import deepcopy
import hashlib
from pathlib import Path
from unittest.mock import patch

from local_ai_hub import agent_context as context, evidence as evidence_module, repo_knowledge as knowledge

_ROOT = "/synthetic-project"
_OLD = b"paid = True\n"
_NEW = b"paid = False\n"


def _row(id, path, *, review="human_review", dependency=None):
    record = {
        "schema_version": 1, "project_id": "synthetic-project", "kind": "business_rule", "id": id,
        "payload": {"title": "Paid order", "statement": f"Statement {id}", "layer": "intended"},
        "provenance": {"origin_kind": "human_review" if review == "human_review" else "manual",
                       **({"review_ref": "review-link"} if review == "review_link" else {})},
        "evidence": [{"schema_version": 1, "path": path, "content_digest": hashlib.sha256(_OLD).hexdigest(),
                      "start_line": 1, "end_line": 1}], "relations": [],
    }
    return {"record": record, "revision": hashlib.sha256(id.encode()).hexdigest(),
            "freshness": "unknown", "authority": "repository_declaration",
            **({"dependency_status": dependency} if dependency else {})}


class _Store:
    def __init__(self, rows):
        self.rows, self.root, self.reads = rows, _ROOT, []
    def read_epoch(self):
        return "epoch"
    def require_read_epoch(self, epoch):
        assert epoch == "epoch"
    def manifest(self):
        return {"project_id": "synthetic-project", "mode": "shared"}, "manifest"
    def catalog(self, **kwargs):
        assert kwargs == {"verify_sources": False, "max_records": 48}
        return {"project_id": "synthetic-project", "complete": True, "issues": [],
                "graph_issues": [], "records": self.rows}
    def get(self, kind, id, **kwargs):
        assert kwargs == {"verify_sources": False}
        self.reads.append((kind, id))
        return next(item for item in self.rows if item["record"]["id"] == id)


def _observe(rows, files, *, budget=512):
    store = _Store(rows)
    reads = []
    def resolve(root, path, strict=True):
        assert root == _ROOT and strict
        return Path(_ROOT) / path if path in files else None
    def digest(source):
        reads.append(source.name)
        return hashlib.sha256(files[source.name]).hexdigest()
    # Actual source status logic sees synthetic bytes. The fake store/path
    # authority is entirely in memory; no repository or user data is read.
    with patch.object(knowledge, "RepoKnowledgeStore", return_value=store), patch.object(
            Path, "is_file", return_value=True), patch.object(
            evidence_module, "_evidence_path_under_root", side_effect=resolve), patch.object(
            evidence_module.EvidenceStore, "_hash_source_file", side_effect=digest), patch.object(
            evidence_module.EvidenceStore, "_git_line_ending_checkout_match", return_value=False):
        changed = tuple(files)
        found = knowledge.build_knowledge_context(_ROOT, "business rules", token_budget=budget, changed_paths=changed)
        get_count, source_reads = len(store.reads), list(reads)
        packed_before = {"success":True,"context":"tech","retrieval":{}}
        packed = knowledge.attach_knowledge_context(packed_before, found, token_budget=1000)
        assert packed_before == {"success":True,"context":"tech","retrieval":{}}
        compiler = object.__new__(context.ContextCompiler)
        request = context.ContextRequest(task_id="test",root=_ROOT,focus=("business rules",),token_budget=budget*4)
        snapshot = context.ContextElement(element_id="snapshot",source_kind="git_change_snapshot",
            content="changes",estimated_tokens=1,reason="synthetic",
            provenance={"changed_paths":changed,"snapshot_fingerprint":"x"})
        warnings = []
        element = compiler._git_change_knowledge_context_element(request,snapshot,warnings)
        assert len(store.reads) == 2 * get_count and reads == 2 * source_reads
    return found, packed, warnings, element, get_count, source_reads


def test_reviewed_stale_and_fresh_rule_surface_exact_metadata_without_more_reads():
    stale, fresh = _row("a-stale","order.py"), _row("z-current","other.py")
    rows = [stale,fresh]
    original = deepcopy(rows)
    found, packed, warnings, element, gets, reads = _observe(rows, {"order.py":_NEW,"other.py":_OLD})
    expected = {"kind":"business_rule","id":"a-stale","record_revision":stale["revision"],
                "review_marker":"human_review_declared","reason":"source_stale"}
    assert found["records"] == found["excluded_stale"] == found["review_marked_stale_count"] == 1
    assert found["review_marked_stale_records"] == [expected]
    assert found["needs_revalidation"] and rows == original
    assert "Statement z-current" in found["text"] and "Statement a-stale" not in found["text"]
    assert packed["retrieval"]["knowledge_review_marked_stale_records"] == [expected]
    assert packed["retrieval"]["knowledge_review_marked_stale_count"] == 1
    assert warnings[0]["code"] == "git_change_review_marked_knowledge_stale"
    assert warnings[0]["review_marked_stale_records"] == [expected]
    assert "a-stale" in element.content and "Statement a-stale" not in element.content
    assert "Statement z-current" in element.content
    assert element.provenance["review_marked_stale_records"] == [expected]
    assert gets == 3 and sorted(reads) == ["order.py","other.py"]


def test_stale_only_produces_actionable_element_and_review_freshness_changes_context():
    stale = _row("a-stale","order.py",review="review_link")
    found, _, warnings, element, gets, reads = _observe([stale], {"order.py":_NEW})
    assert found["text"] == "" and found["records"] == 0
    assert found["review_marked_stale_records"][0]["review_marker"] == "review_link_present"
    assert len(warnings) == 1 and element is not None
    assert element.source_kind == "repository_knowledge" and "business_rule/a-stale" in element.content
    assert "Statement a-stale" not in element.content
    assert gets == 1 and reads == ["order.py"]
    _, _, _, fresh, _, _ = _observe([stale], {"order.py":_OLD})
    assert fresh.element_id == element.element_id and fresh.content != element.content
    first = context.CompiledContext([fresh],fresh.estimated_tokens,512)
    next_ = context.CompiledContext([element],element.estimated_tokens,512)
    assert first.etag() != next_.etag()


def test_only_observed_review_marked_stale_not_unreviewed_or_unknown_is_reported():
    rows = [_row("manual-stale","order.py",review="manual"),
            _row("review-unknown","missing.py")]
    found, packed, warnings, _, _, _ = _observe(rows, {"order.py":_NEW})
    assert found["excluded_stale"] == 1 and "review_marked_stale_count" not in found
    assert "knowledge_review_marked_stale_count" not in packed["retrieval"]
    assert not any(w["code"] == "git_change_review_marked_knowledge_stale" for w in warnings)
    assert found["needs_revalidation"]


def test_dependency_stale_and_bounded_review_records_reuse_same_source_check():
    rows = [_row(f"review-{i}","order.py",dependency="stale") for i in range(6)]
    found, packed, warnings, element, gets, reads = _observe(rows, {"order.py":_OLD})
    assert found["excluded_stale"] == found["review_marked_stale_count"] == 6
    refs = found["review_marked_stale_records"]
    assert len(refs) == 4 and all(ref["reason"] == "dependency_stale" for ref in refs)
    assert packed["retrieval"]["knowledge_review_marked_stale_count"] == 6
    assert warnings[0]["review_marked_stale_count"] == 6 and "6 review-marked" in element.content
    assert gets == 6 and reads == ["order.py"]


def test_notice_does_not_displace_current_advisory_text_at_budget():
    from local_ai_hub.budget import estimate_tokens
    rows = [_row("a-stale","order.py"),_row("z-current","other.py")]
    found, _, _, _, _, _ = _observe(rows, {"order.py":_NEW,"other.py":_OLD})
    budget = estimate_tokens(found["text"])
    found, _, warnings, element, _, _ = _observe(rows, {"order.py":_NEW,"other.py":_OLD},budget=budget)
    assert found["records"] == 1 and warnings[0]["code"] == "git_change_review_marked_knowledge_stale"
    assert element.content == found["text"] and element.estimated_tokens <= budget
    assert "Statement z-current" in element.content and "Statement a-stale" not in element.content


def test_changed_stale_receipt_changes_etag_even_when_fresh_text_cannot_change():
    from local_ai_hub.budget import estimate_tokens
    fresh = _row("z-current","other.py")
    first = [_row("a-stale","order.py"),fresh]
    second = [_row("b-stale","order.py"),fresh]
    files = {"order.py":_NEW,"other.py":_OLD}
    found, _, _, _, _, _ = _observe(first,files)
    budget = estimate_tokens(found["text"])
    _, _, warning1, element1, _, _ = _observe(first,files,budget=budget)
    _, _, warning2, element2, _, _ = _observe(second,files,budget=budget)
    assert element1.content == element2.content == found["text"]
    assert element1.element_id == element2.element_id
    assert warning1[0]["review_marked_stale_records"][0]["id"] == "a-stale"
    assert warning2[0]["review_marked_stale_records"][0]["id"] == "b-stale"
    before = context.CompiledContext([element1],element1.estimated_tokens,budget)
    after = context.CompiledContext([element2],element2.estimated_tokens,budget)
    assert before.etag() != after.etag()
