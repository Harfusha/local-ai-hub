from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from unittest.mock import MagicMock

import pytest

from capability_evidence_support import identity
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.cache import MemoryLRUCache
from local_ai_hub.evidence import EvidenceStore
from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.task_products import TaskProductStore, lookup_named_gaps, normalize_named_gaps


def _source(tmp_path, name="module.py", text="  exact source\r\nsecond line\n"):
    (tmp_path / name).write_bytes(text.encode("utf-8"))
    return {"root": str(tmp_path), "path": name, "source_hash": hashlib.sha256(text.encode()).hexdigest(),
            "start_line": 1, "end_line": len(text.splitlines()), "text": text, "evidence_id": "E" + "a" * 20}


def _memory(text="  supplied text\r\n"):
    return {"source_id": "request_text", "sha256": hashlib.sha256(text.encode()).hexdigest(), "text": text}


def _semantic(**changes):
    return {**identity(), "qualification_id": "synthetic-qualified-task", **changes}


def _store(tmp_path):
    return TaskProductStore(ArtifactStore(tmp_path / "state"), MemoryLRUCache())


def _publish(store, sources, **kwargs):
    return store.publish(purpose="source facts", contract="facts-v1", output_type="object",
                         output=kwargs.pop("output", {"fact": "bounded fact"}), sources=sources, **kwargs)


def test_exact_products_preserve_evidence_and_ignore_unrelated_model_or_file_changes(tmp_path):
    source = _source(tmp_path)
    store = _store(tmp_path)
    published = _publish(store, [source])
    assert published["success"] and published["complete"] and not published["goal_complete"]
    assert published["sources"][0]["text"] == source["text"]
    assert published["sources"][0]["evidence_id"] == source["evidence_id"]
    extra = _source(tmp_path, "unrelated.py", "unrelated version two\n")
    reused = store.reuse(published["reference"], live_sources=[source, extra],
                         semantic_identity=_semantic(model_digest="f" * 64))
    assert reused["success"] and reused["reused"]
    assert reused["output"] == {"type": "object", "value": {"fact": "bounded fact"}}
    assert not reused["goal_complete"]
    reused["sources"][0]["text"] = "caller mutation"
    again = store.lookup(purpose="source facts", contract="facts-v1", output_type="object", sources=[source])
    assert again["success"] and again["sources"][0]["text"] == source["text"]
    assert again["artifact_id"] == published["artifact_id"]


@pytest.mark.parametrize("change", [
    {"model_digest": "e" * 64}, {"prompt_contract": "different-prompt"},
    {"execution_settings_hash": "f" * 64},
])
def test_semantic_products_require_current_execution_identity(tmp_path, change):
    store, source = _store(tmp_path), _memory()
    product = _publish(store, [source], kind="semantic", semantic_identity=_semantic())
    assert product["success"], product
    assert store.reuse(product["reference"], live_sources=[source], semantic_identity=_semantic())["success"]
    stale = store.reuse(product["reference"], live_sources=[source], semantic_identity=_semantic(**change))
    assert not stale["success"] and stale["error_code"] == "semantic_identity_changed"
    lookup = store.lookup(purpose="source facts", contract="facts-v1", output_type="object",
                          sources=[source], kind="semantic", semantic_identity=_semantic(**change))
    assert lookup["error_code"] == "product_not_found"


def test_semantic_products_do_not_require_a_qualification_receipt(tmp_path):
    store, source = _store(tmp_path), _memory()
    identity = _semantic()
    identity.pop("qualification_id")
    product = _publish(store, [source], kind="semantic", semantic_identity=identity)
    assert product["success"], product
    assert store.reuse(product["reference"], live_sources=[source], semantic_identity=identity)["success"]
    assert store.reuse(product["reference"], live_sources=[source],
                       semantic_identity=_semantic(qualification_id="unrelated"))["success"]


def test_memory_source_text_hash_and_file_revision_are_rechecked_on_reuse(tmp_path):
    store = _store(tmp_path)
    memory = _memory()
    assert _publish(store, [memory])["success"]
    bad = _publish(store, [{**memory, "text": memory["text"] + "changed"}])
    assert bad["error_code"] == "source_hash_mismatch"
    source = _source(tmp_path)
    product = _publish(store, [source])
    changed = _source(tmp_path, text="new source\n")
    stale = store.reuse(product["reference"], live_sources=[changed])
    assert stale["error_code"] == "source_identity_changed" and not stale["complete"]


def test_dependent_synthesis_rechecks_independent_semantic_child_identity(tmp_path):
    store, source = _store(tmp_path), _memory()
    leaf = _publish(store, [source], kind="semantic", semantic_identity=_semantic())
    arguments = {"purpose": "synthesis", "contract": "synthesis-v1", "output_type": "object",
                 "output": {"summary": "validated local result"}, "sources": [],
                 "dependencies": [leaf["reference"]], "live_sources": [source]}
    assert store.publish(**arguments)["error_code"] == "dependency_identity_unavailable"
    identities = {leaf["reference"]["product_id"]: _semantic()}
    synthesis = store.publish(**arguments, dependency_semantic_identities=identities)
    assert synthesis["success"] and not synthesis["goal_complete"]
    assert store.reuse(synthesis["reference"], live_sources=[source], dependencies=[leaf["reference"]],
                       dependency_semantic_identities=identities)["success"]
    changed = {leaf["reference"]["product_id"]: _semantic(model_digest="e" * 64)}
    reused = store.reuse(synthesis["reference"], live_sources=[source], dependencies=[leaf["reference"]],
                         dependency_semantic_identities=changed)
    assert not reused["success"] and reused["error_code"] == "dependency_identity_changed"


def test_nested_unresolved_execution_remains_inspectable_but_uncached(tmp_path):
    store = _store(tmp_path)
    result = _publish(store, [_memory()], output={"steps": [{"outcome_unknown": True, "job_id": "draining-child"}]})
    assert not result["success"] and result["validation"] == "partial"
    assert result["output"]["value"]["steps"][0]["job_id"] == "draining-child"
    assert store.cache.get(result["reference"]["cache_key"]) is None


def test_transitive_synthesis_does_not_reuse_superseded_grandchild(tmp_path):
    store, source = _store(tmp_path), _memory()
    leaf = _publish(store, [source])
    middle = store.publish(purpose="middle", contract="v1", output_type="text", output="middle result",
                           sources=[], dependencies=[leaf["reference"]], live_sources=[source])
    final = store.publish(purpose="final", contract="v1", output_type="text", output="final result",
                          sources=[], dependencies=[middle["reference"]], live_sources=[source])
    assert final["success"] and not final["goal_complete"]
    replacement = _publish(store, [source], output={"fact": "revised leaf result"})
    assert replacement["reference"]["product_id"] != leaf["reference"]["product_id"]
    stale = store.reuse(final["reference"], live_sources=[source], dependencies=[middle["reference"]])
    assert stale["error_code"] == "product_identity_changed" and not stale["success"]


def test_synthesis_requires_current_dependency_content_and_all_source_identities(tmp_path):
    store = _store(tmp_path)
    left, right = _source(tmp_path, "left.py", "left\n"), _source(tmp_path, "right.py", "right\n")
    leaves = [_publish(store, [source]) for source in (left, right)]
    references = [leaf["reference"] for leaf in leaves]
    combined = store.publish(purpose="dependent synthesis", contract="synthesis-v1", output_type="object",
                             output={"summary": "both leaves", "goal_complete": True}, sources=[],
                             dependencies=references, live_sources=[left, right])
    assert combined["success"] and not combined["goal_complete"]
    assert store.reuse(combined["reference"], live_sources=[left, right], dependencies=references)["success"]
    assert not store.reuse(combined["reference"], live_sources=[left], dependencies=references)["success"]
    replaced = _publish(store, [left], output={"fact": "new validated leaf content"})
    assert replaced["reference"]["cache_key"] == leaves[0]["reference"]["cache_key"]
    assert replaced["reference"]["product_id"] != leaves[0]["reference"]["product_id"]
    stale = store.reuse(combined["reference"], live_sources=[left, right], dependencies=references)
    assert stale["error_code"] == "product_identity_changed"
    changed_references = [replaced["reference"], references[1]]
    assert store.reuse(combined["reference"], live_sources=[left, right],
                       dependencies=changed_references)["error_code"] == "dependency_identity_changed"


@pytest.mark.parametrize("extra", [
    {"outcome_unknown": True}, {"in_progress": True}, {"cleanup_unconfirmed": True}, {"terminal": False},
])
def test_unknown_leaf_remains_inspectable_and_preserves_recovery_without_being_cached(tmp_path, extra):
    store = _store(tmp_path)
    source = _memory()
    product = _publish(store, [source], output={"success": False, "scheduler_job_id": 71, **extra})
    assert product["state"] == "partial" and not product["success"] and not product["reusable"]
    assert product["output"]["value"]["scheduler_job_id"] == 71
    assert store.cache.get(product["reference"]["cache_key"]) is None
    artifact = store.artifacts.get(product["artifact_id"], max_chars=50_000)
    assert artifact["success"]
    assert json.loads(artifact["text"])["output"]["value"]["scheduler_job_id"] == 71
    assert store.lookup(purpose="source facts", contract="facts-v1", output_type="object",
                        sources=[source])["error_code"] == "product_not_found"


def test_product_contract_bounds_and_artifact_failure_do_not_claim_reuse(tmp_path, monkeypatch):
    store = _store(tmp_path)
    source = _memory()
    assert _publish(store, [source], output={"bad": float("nan")})["error_code"] == "invalid_product_output"
    assert _publish(store, [], output={})["error_code"] == "unscoped_product"
    assert store.publish(purpose="x", contract="v1", output_type="array", output={}, sources=[source])["error_code"] == "invalid_product_output"
    assert _publish(store, [source], output={"large": "x" * 200_000})["error_code"] == "product_limit"
    product = _publish(store, [source])
    monkeypatch.setattr(store.artifacts, "get", lambda *_args, **_kwargs: {"success": False})
    assert store.reuse(product["reference"], live_sources=[source])["error_code"] == "product_artifact_unavailable"


def test_cache_write_failure_keeps_structured_partial_status(tmp_path):
    store = _store(tmp_path)
    store.cache.set = MagicMock(side_effect=sqlite3.OperationalError("busy"))
    result = _publish(store, [_memory()])
    assert not result["success"] and result["state"] == "partial"
    assert result["error_code"] == "product_store_unavailable"


@pytest.mark.parametrize("text", ["  exact source\nsecond line\n", "  exact source\r\nsecond line\n", "1: literal source\n2: still literal\n"])
def test_named_gap_reads_preserve_exact_text_evidence_and_missing_scope_without_scanning(tmp_path, text):
    source = _source(tmp_path, text=text)
    repo = RepositoryTools({})
    repo.search = MagicMock(side_effect=AssertionError("named gaps must not search"))
    evidence = EvidenceStore(tmp_path / "evidence")
    gaps = [{"name": "implementation", "path": source["path"], "start_line": 1, "end_line": 2},
            {"name": "missing test", "path": "not-present.py", "start_line": 1, "end_line": 2}]
    result = lookup_named_gaps(repo, root=str(tmp_path), gaps=gaps, evidence_store=evidence)
    assert not result["complete"] and not result["goal_complete"] and result["state"] == "partial"
    assert result["sources"][0]["text"] == source["text"]
    assert result["evidence"][0]["text"] == source["text"]
    assert source["text"] in result["context"]
    assert result["sources"][0]["source_hash"] == source["source_hash"]
    if "\r" not in text and not text.startswith("1: "):
        assert result["sources"][0]["evidence_id"].startswith("E")
    else:
        # The existing evidence owner normalizes CRLF during verification and
        # removes display-like line prefixes. Never attach its ID to other bytes.
        assert "evidence_id" not in result["sources"][0]
    assert result["unresolved"] == [{"name": "missing test", "path": "not-present.py", "reason": "source_missing_or_unsafe"}]
    repo.search.assert_not_called()


@pytest.mark.parametrize("path", ["../outside", "/outside", r"C:\outside", r"\\server\outside", "./file", "*.py", "file:stream"])
def test_named_gap_scope_errors_stop_before_file_read_or_root_widening(tmp_path, monkeypatch, path):
    monkeypatch.setattr("local_ai_hub.task_products.read_source_document",
                        lambda *_args, **_kwargs: pytest.fail("invalid scope performed a read"))
    result = lookup_named_gaps(RepositoryTools({}), root=str(tmp_path), gaps=[{"name": "exact", "path": path}])
    assert not result["success"] and result["state"] == "rejected"
    assert result["sources"] == [] and result["context"] == ""


def test_named_gap_symlink_escape_and_old_hash_never_return_foreign_or_stale_text(tmp_path):
    workspace = tmp_path / "repo"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("foreign private text")
    try:
        (workspace / "link.txt").symlink_to(outside)
    except NotImplementedError as error:
        pytest.skip(f"symlink creation unavailable: {error}")
    except OSError as error:
        if getattr(error, "winerror", None) != 1314:
            raise
        pytest.skip(f"symlink creation unavailable: {error}")
    _source(workspace, text="current source\n")
    result = lookup_named_gaps(RepositoryTools({}), root=str(workspace), gaps=[
        {"name": "link", "path": "link.txt"},
    ])
    assert not result["complete"] and result["sources"] == []
    assert "foreign private text" not in json.dumps(result)
    assert result["unresolved"] == [{
        "name": "link", "path": "link.txt", "reason": "source_missing_or_unsafe",
    }]


def test_named_gap_old_hash_never_returns_stale_text(tmp_path):
    _source(tmp_path, text="current source\n")
    result = lookup_named_gaps(RepositoryTools({}), root=str(tmp_path), gaps=[
        {"name": "old revision", "path": "module.py", "expected_file_sha256": "f" * 64},
    ])
    assert not result["complete"] and result["sources"] == []
    assert result["unresolved"] == [{
        "name": "old revision", "path": "module.py",
        "reason": "source_revision_changed_or_unavailable",
    }]


@pytest.mark.parametrize("stop", ["deadline", "cancel"])
def test_named_gap_respects_request_deadline_and_cancellation_before_source_read(tmp_path, monkeypatch, stop):
    _source(tmp_path)
    monkeypatch.setattr("local_ai_hub.task_products.read_source_document",
                        lambda *_args, **_kwargs: pytest.fail("stopped request performed a read"))
    cancel = threading.Event()
    if stop == "cancel":
        cancel.set()
    with deadline_scope(MonotonicDeadline.from_timeout(0 if stop == "deadline" else 10)):
        result = lookup_named_gaps(RepositoryTools({}), root=str(tmp_path),
                                  gaps=[{"name": "exact", "path": "module.py"}], cancel_event=cancel)
    assert result["unresolved"][0]["reason"] == ("cancelled" if stop == "cancel" else "request_deadline_exceeded")
    assert not result["complete"] and not result["goal_complete"]


def test_named_gap_json_budget_and_source_read_limit_are_real_bounds(tmp_path):
    _source(tmp_path, text="ž" * 2000 + "\n")
    result = lookup_named_gaps(RepositoryTools({}), root=str(tmp_path),
                              gaps=[{"name": "exact", "path": "module.py"}], max_bytes=2048)
    assert not result["complete"] and result["unresolved"][0]["reason"] == "gap_output_byte_limit"
    assert len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()) <= 2048
    (tmp_path / "large.py").write_bytes(b"x" * (4 * 1024 * 1024 + 1))
    result = lookup_named_gaps(RepositoryTools({}), root=str(tmp_path), gaps=[{"name": "large", "path": "large.py"}])
    assert result["unresolved"][0]["reason"] == "source_read_byte_limit"


def test_named_gap_normalizer_is_pure_bounded_and_rejects_ambiguous_fields():
    assert normalize_named_gaps([{"name": "slice", "path": "src/file.py", "start_line": 50}])[0]["end_line"] == 129
    with pytest.raises(ValueError):
        normalize_named_gaps([{"name": "slice", "path": "src/file.py", "pattern": "broad search"}])
    with pytest.raises(ValueError):
        normalize_named_gaps([{"name": str(index), "path": "src/file.py"} for index in range(9)])
    with pytest.raises(ValueError):
        normalize_named_gaps([{"name": "slice", "path": "src/file.py", "end_line": 201}])


def test_named_ranges_share_one_verified_file_read(tmp_path, monkeypatch):
    from local_ai_hub import task_products

    source = tmp_path / "module.py"
    source.write_text("a = 1\nb = 2\nc = 3\nd = 4\ne = 5\n" + "#" * 1_100_000, encoding="utf-8")
    original = task_products.read_source_document
    reads = []

    def read(*args, **kwargs):
        reads.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(task_products, "read_source_document", read)
    gaps = [{"name": str(line), "path": "module.py", "start_line": line, "end_line": line}
            for line in range(1, 6)]
    result = lookup_named_gaps(RepositoryTools({}), root=str(tmp_path), gaps=gaps)
    assert result["complete"] and len(result["sources"]) == 5
    assert len(reads) == 1
    assert [row["text"].strip() for row in result["sources"]] == ["a = 1", "b = 2", "c = 3", "d = 4", "e = 5"]


def test_named_snapshot_rejects_changed_file_or_mismatched_pin(tmp_path, monkeypatch):
    from local_ai_hub import task_products

    source = tmp_path / "module.py"
    source.write_text("a = 1\nb = 2\n", encoding="utf-8")
    original = task_products.slice_source_document

    def slice_then_change(*args, **kwargs):
        result = original(*args, **kwargs)
        source.write_text("a = 100\nb = 200\n", encoding="utf-8")
        return result

    monkeypatch.setattr(task_products, "slice_source_document", slice_then_change)
    result = lookup_named_gaps(RepositoryTools({}), root=str(tmp_path), gaps=[
        {"name": "first", "path": "module.py", "start_line": 1, "end_line": 1},
        {"name": "second", "path": "module.py", "start_line": 2, "end_line": 2},
    ])
    assert not result["complete"] and len(result["sources"]) == 1
    assert result["unresolved"] == [{"name": "second", "path": "module.py",
                                      "reason": "source_revision_changed_or_unavailable"}]
    monkeypatch.setattr(task_products, "slice_source_document", original)
    result = lookup_named_gaps(RepositoryTools({}), root=str(tmp_path), gaps=[
        {"name": "current", "path": "module.py", "start_line": 1, "end_line": 1},
        {"name": "old", "path": "module.py", "expected_file_sha256": "f" * 64},
    ])
    assert len(result["sources"]) == 1 and result["unresolved"][0]["name"] == "old"
