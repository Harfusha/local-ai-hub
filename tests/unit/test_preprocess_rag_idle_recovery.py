import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from local_ai_hub.rag import RAGStore
from test_preprocess_rag_projection_loop import _build, _row


def test_preempted_rag_deletion_remains_pending(tmp_path, monkeypatch):
    with _build(tmp_path, monkeypatch) as (root, prep, rag, _embed):
        workspace = _finish_rag(prep, root)
        assert rag.indexed_paths(workspace=workspace, paths=["package.json"]) == {"package.json"}
        (root / "package.json").unlink()
        publish = rag.index_paths_step

        def preempt_publication(*args, **kwargs):
            kwargs["should_yield"] = lambda: True
            return publish(*args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(rag, "index_paths_step", preempt_publication)
            result = rag.index_step(str(root), workspace=workspace, max_files=100)
        assert result["preempted"] is True
        assert rag.indexed_paths(workspace=workspace, paths=["package.json"]) == {"package.json"}
        result = rag.index_step(str(root), workspace=workspace, max_files=100)
        assert result["success"] is True
        assert result["deleted_files"] == 1
        assert rag.indexed_paths(workspace=workspace, paths=["package.json"]) == set()


@pytest.mark.parametrize("change", ["forget", "workspace", "registered_at", "generation", "inventory_completed_generation", "inventory_request_generation"])
def test_rag_receipt_belongs_to_selected_registration(tmp_path, monkeypatch, change):
    with _build(tmp_path, monkeypatch) as (root, prep, rag, _embed):
        row = _row(prep, root)
        key = str(root)
        publish = rag.index_paths_step
        progress = []

        def replace_before_ack(*args, **kwargs):
            result = publish(*args, **kwargs)
            assert result["success"]
            if change == "forget":
                prep._forget_project_runtime(key)
            else:
                value = "replacement" if change == "workspace" else row[change] + 1
                with closing(prep._connect()) as con:
                    con.execute(f"UPDATE projects SET {change}=? WHERE root=?", (value, key))
                    con.commit()
            return result

        monkeypatch.setattr(rag, "index_paths_step", replace_before_ack)
        monkeypatch.setattr(prep, "_record_progress", lambda *args: progress.append(args))
        accepted = change == "inventory_request_generation"
        assert prep._step_rag(row) is accepted
        assert bool(progress) is accepted
        with closing(prep._connect()) as con:
            count = con.execute(
                "SELECT COUNT(*) FROM file_refs WHERE root=? AND rag_hash=content_hash", (key,)
            ).fetchone()[0]
        assert bool(count) is accepted


def _finish_rag(prep, root):
    row = _row(prep, root)
    for _ in range(8):
        assert prep._step_rag(row)
        if str(root) in prep._rag_inventory_digests:
            return row["workspace"]
    raise AssertionError("RAG did not reach a measured idle inventory")


@pytest.mark.parametrize("stage", ["page", "full_missing", "full_present"])
def test_forgetting_registration_during_audit_discards_stale_result(tmp_path, monkeypatch, stage):
    with _build(tmp_path, monkeypatch) as (root, prep, rag, _embed):
        workspace = _finish_rag(prep, root)
        key = str(root)
        with closing(prep._connect()) as con:
            before = con.execute("SELECT rag_hash FROM file_refs WHERE root=?", (key,)).fetchone()[0]
        assert before

        reads = []

        def forget_during_read(**kwargs):
            reads.append(kwargs["workspace"])
            if stage != "page" and len(reads) == 1:
                return set(kwargs["paths"])
            prep._forget_project_runtime(key)
            return set(kwargs["paths"]) if stage == "full_present" else set()

        monkeypatch.setattr(rag, "indexed_paths", forget_during_read)
        monkeypatch.setattr(rag, "prune_missing", lambda *_a, **_kw: pytest.fail("stale prune"))
        assert not prep._step_rag({"root": key, "workspace": workspace, "force_refresh": True})
        assert reads == [workspace] * (1 if stage == "page" else 2)
        assert key not in prep._rag_sync_audit_cursors
        assert key not in prep._rag_inventory_digests
        assert key not in prep._rag_audit_scopes
        with closing(prep._connect()) as con:
            assert con.execute("SELECT rag_hash FROM file_refs WHERE root=?", (key,)).fetchone()[0] == before


@pytest.mark.parametrize("stage", ["page", "coverage", "full_missing", "full_present", "prune"])
def test_rag_audit_does_not_publish_over_new_registration(tmp_path, monkeypatch, stage):
    with _build(tmp_path, monkeypatch) as (root, prep, rag, _embed):
        workspace = _finish_rag(prep, root)
        key = str(root)
        prep._set_project(key, phase="rag", status="queued")
        row = _row(prep, root)
        row["force_refresh"] = True
        events = []

        def replace():
            # A different registry connection cannot clear this worker's
            # in-memory audit scope. The persisted registration must suffice.
            with closing(prep._connect()) as con, con:
                con.execute("UPDATE projects SET registered_at=registered_at+10,phase='inventory' WHERE root=?",
                            (key,))
            events.append("replace")

        def indexed(*, workspace, paths):
            events.append("lookup")
            if stage == "page" or (len(events) == 2 and stage.startswith("full_")):
                replace()
                if stage != "full_present":
                    return set()
            return set(paths)

        def prune(*args, **kwargs):
            events.append("prune")
            if stage == "prune":
                replace()
            return 0

        def coverage(*args):
            replace()
            return {}

        if stage == "coverage":
            monkeypatch.setattr(rag, "workspace_stats", coverage)
        monkeypatch.setattr(rag, "indexed_paths", indexed)
        monkeypatch.setattr(rag, "indexed_lexical_paths", lambda **kwargs: set())
        monkeypatch.setattr(rag, "prune_missing", prune)
        monkeypatch.setattr(rag, "index_paths_step", lambda *a, **k: pytest.fail("stale reindex"))
        progress = prep._step_rag(row)
        assert events.count("replace") == 1
        assert ("prune" in events) == (stage == "prune")
        assert _row(prep, root)["phase"] == "inventory"
        with closing(prep._connect()) as con:
            assert con.execute("SELECT rag_hash=content_hash FROM file_refs WHERE root=?", (key,)).fetchone()[0]
        assert progress is False
        assert workspace == row["workspace"]


def test_inventory_requested_while_pruning_keeps_completed_audit(tmp_path, monkeypatch):
    with _build(tmp_path, monkeypatch) as (root, prep, rag, _embed):
        _finish_rag(prep, root)
        key = str(root)
        prep._set_project(key, phase="rag", status="queued")
        row = _row(prep, root)
        row["force_refresh"] = True
        prune = rag.prune_missing

        def request_scan(*args, **kwargs):
            result = prune(*args, **kwargs)
            assert prep.request_project_inventory(key, content_recheck=True)
            return result

        monkeypatch.setattr(rag, "prune_missing", request_scan)
        assert prep._step_rag(row)
        current = _row(prep, root)
        assert current["phase"] == "files"
        assert current["inventory_completed_generation"] == row["inventory_completed_generation"]
        assert current["inventory_request_generation"] == row["inventory_request_generation"] + 1
        assert current["inventory_content_recheck_generation"] == current["inventory_request_generation"]
        assert prep._step(current)
        assert _row(prep, root)["phase"] == "inventory"


def test_lexical_requeue_cannot_replace_inventory_after_sibling_publication(tmp_path, monkeypatch):
    with _build(tmp_path, monkeypatch, extras=True) as (root, prep, rag, _embed):
        key = str(root)
        row = _row(prep, root)
        progress = []

        def partial(*_args, paths, expected_source_sha256, **_kwargs):
            assert "stale.py" in paths and len(paths) > 1
            published = [path for path in paths if path != "stale.py"]
            return {
                "success": True, "processed_paths": published,
                "processed_source_sha256": {p: expected_source_sha256[p] for p in published},
                "inventory_stale_paths": [], "read_uncertain_paths": ["stale.py"],
            }

        def replace_after_publication(root_key, count):
            progress.append(count)
            with closing(prep._connect()) as con, con:
                con.execute("UPDATE projects SET generation=generation+1,phase='inventory' WHERE root=?",
                            (root_key,))

        monkeypatch.setattr(rag, "index_paths_step", partial)
        monkeypatch.setattr(prep, "_record_progress", replace_after_publication)
        result = prep._step_rag(row)
        assert progress == [2]
        assert _row(prep, root)["phase"] == "inventory"
        assert result is False


def test_reopened_rag_recovers_missing_chunks_after_idle(tmp_path, monkeypatch):
    with _build(tmp_path, monkeypatch) as (root, prep, rag, embed):
        workspace = _finish_rag(prep, root)
        assert rag.indexed_paths(workspace=workspace, paths=["package.json"]) == {"package.json"}
        old_digest = prep._rag_inventory_digests[str(root)][0]
        with closing(rag._connect()) as con, con:
            con.execute("DELETE FROM chunks WHERE workspace=?", (workspace,))
            rag._bump_workspace_index_generation(con, workspace)

        reopened = RAGStore(rag.config, services=embed)
        prep.rag = reopened
        # A restarted store must observe the persisted generation and missing rows.
        assert reopened.indexed_paths(workspace=workspace, paths=["package.json"]) == set()
        row = {"root": str(root), "workspace": workspace}
        assert prep._step_rag(row)
        _finish_rag(prep, root)
        assert reopened.indexed_paths(workspace=workspace, paths=["package.json"]) == {"package.json"}
        assert prep._rag_inventory_digests[str(root)][0] != old_digest


def test_idle_sqlite_error_never_caches_unknown_coverage(tmp_path, monkeypatch):
    with _build(tmp_path, monkeypatch) as (root, prep, rag, _embed):
        workspace = _finish_rag(prep, root)
        original = rag.workspace_stats

        def unavailable(*args, **kwargs):
            # Exercise the actual SQLite error path for the coverage query.
            with closing(sqlite3.connect(":memory:")) as broken:
                return original(*args, **kwargs, _connection=broken)

        monkeypatch.setattr(rag, "workspace_stats", unavailable)
        assert prep._step_rag({"root": str(root), "workspace": workspace})
        assert str(root) not in prep._rag_inventory_digests
        monkeypatch.setattr(rag, "workspace_stats", original)
        _finish_rag(prep, root)
        assert str(root) in prep._rag_inventory_digests


def test_concurrent_generation_writers_invalidate_idle_digest(tmp_path, monkeypatch):
    with _build(tmp_path, monkeypatch) as (root, prep, rag, _embed):
        workspace = _finish_rag(prep, root)
        old_digest = prep._rag_inventory_digests[str(root)][0]
        initial = rag.workspace_stats([workspace])[workspace]["index_generation"]
        barrier = threading.Barrier(2)

        def write_generations():
            barrier.wait(timeout=10)
            for _ in range(12):
                with closing(rag._connect()) as con, con:
                    con.execute("BEGIN IMMEDIATE")
                    rag._bump_workspace_index_generation(con, workspace)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(write_generations) for _ in range(2)]
            for future in futures:
                future.result(timeout=30)
        assert rag.workspace_stats([workspace])[workspace]["index_generation"] == initial + 24
        assert prep._step_rag({"root": str(root), "workspace": workspace})
        assert prep._rag_inventory_digests[str(root)][0] != old_digest


def test_concurrent_inventory_writers_invalidate_idle_digest(tmp_path, monkeypatch):
    with _build(tmp_path, monkeypatch) as (root, prep, _rag, _embed):
        workspace = _finish_rag(prep, root)
        old_digest = prep._rag_inventory_digests[str(root)][0]
        barrier = threading.Barrier(2)

        def revision():
            with closing(prep._connect()) as con:
                return con.execute(
                    "SELECT revision FROM file_refs_revision WHERE root=?", (str(root),)
                ).fetchone()[0]

        initial = revision()

        def write_inventory():
            barrier.wait(timeout=10)
            for _ in range(8):
                with closing(prep._connect()) as con, con:
                    con.execute("BEGIN IMMEDIATE")
                    con.execute("UPDATE file_refs SET size=size+1 WHERE root=?", (str(root),))
                    con.execute("UPDATE file_refs SET size=size-1 WHERE root=?", (str(root),))

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(write_inventory) for _ in range(2)]
            for future in futures:
                future.result(timeout=30)
        assert revision() == initial + 32
        assert prep._step_rag({"root": str(root), "workspace": workspace})
        assert prep._rag_inventory_digests[str(root)][0] != old_digest
