import hashlib
import json
from contextlib import closing
from unittest.mock import MagicMock

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("page_size", [1, 256])
def test_singleton_timeout_does_not_starve_healthy_files_and_recovers(tmp_path, monkeypatch, page_size):
    root = tmp_path / "repo"
    root.mkdir()
    files = ("a_timeout.py", "z_healthy.py")
    for path in files:
        (root / path).write_text("def target(): return 1\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "reject_temp_projects": False},
              "code_index": {"max_index_bytes": 10000000}}
    services = MagicMock()
    services.evidence_store.recent_paths.return_value = []
    index = MagicMock()
    index.prune.return_value = {"success": True}
    index.reserve_minimum_write_budget.return_value = {}
    completed, attempts = set(), []
    failing = {"a_timeout.py"}

    def pending(_root, refs):
        return [(path, digest) for path, digest in refs if path not in completed]

    def update(_root, refs):
        paths = [path for path, _ in refs]
        attempts.extend(paths)
        if any(path in failing for path in paths):
            raise TimeoutError("synthetic parser timeout")
        completed.update(paths)
        return {"files_processed": len(paths), "cached": 0}

    index.files_needing_reindex.side_effect = pending
    index.update_files_batch.side_effect = update
    monkeypatch.setattr("local_ai_hub.preprocess_code_index._CODE_INDEX_SCAN_PAGE_SIZE", page_size)
    monkeypatch.setattr("local_ai_hub.code_index_demand.one_hop_related_files", lambda *_a, **_kw: [])
    prep = ProjectPreprocessor(config, services, MagicMock(), MagicMock(), MagicMock(),
                               RepositoryTools(config), index)
    prep._init_db()
    prep.cfg = {**prep.cfg, "code_index_files_per_step": 1}
    prep._project_path_allowed = lambda *_a, **_kw: True
    prep._proactive_git_seeds = lambda *_a: []
    prep._record_progress = lambda *_a: None
    try:
        with closing(prep._connect()) as con, con:
            con.execute("INSERT INTO projects(root,workspace,status,phase,generation,registered_at,updated_at) "
                        "VALUES(?,?,'queued','code_index',1,0,0)", (str(root), "workspace"))
            for path in files:
                content = (root / path).read_bytes()
                stat = (root / path).stat()
                con.execute("INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,generation,updated_at) "
                            "VALUES(?,?,?,?,?,0,1,0)",
                            (str(root), path, hashlib.sha256(content).hexdigest(),
                             stat.st_size, stat.st_mtime_ns))

        for _ in range(12):
            row = dict(prep._project_row(str(root)))
            if row["phase"] == "deterministic":
                break
            prep._step_code_index(row)
        row = dict(prep._project_row(str(root)))
        assert row["phase"] == "deterministic"
        assert attempts.count("a_timeout.py") == 1
        assert attempts.count("z_healthy.py") == 1
        assert completed == {"z_healthy.py"}
        stats = json.loads(row["stats_json"])
        assert stats["code_index_deferred"] is True
        assert stats["code_index_timeout_deferred"] is True

        prep._set_project(str(root), phase="complete", status="complete", last_complete_at=1)
        row = dict(prep._project_row(str(root)))
        assert row["phase"] == "code_index" and row["status"] == "waiting"
        assert row["last_error"] == "code_index_batch_failed:TimeoutError"
        assert row["retry_after"] > 0 and not row["last_complete_at"]

        # Simulate the retry deadline and lose the in-memory scan cursor.
        # A persistent timeout must stay incomplete, with a new deadline.
        prep._code_index_scan_cursors.clear()
        prep._invalidate_status_cache()
        assert prep.status()["projects"][0]["error_code"] == "code_index_timeout"

        def admit_due_retry():
            assert prep._next_cpu_project(cpu_index_only=True) is None
            # Advance only the stored deadline. The scheduler must reopen
            # the waiting row itself, without a manual resume or forced scan.
            prep._set_project(str(root), retry_after=0, next_check_at=0)
            ready = prep._next_cpu_project(cpu_index_only=True)
            assert ready["root"] == str(root) and ready["phase"] == "code_index"
            assert ready["status"] == "queued"

        admit_due_retry()
        for _ in range(4):
            prep._step_code_index(dict(prep._project_row(str(root))))
            row = dict(prep._project_row(str(root)))
            if row["retry_after"]:
                break
        assert row["phase"] == "code_index" and row["retry_after"] > 0
        assert row["last_error"] == "code_index_batch_failed:TimeoutError"
        assert not row["last_complete_at"]
        assert attempts.count("a_timeout.py") == 2
        assert attempts.count("z_healthy.py") == 1

        failing.clear()
        admit_due_retry()
        for _ in range(4):
            row = dict(prep._project_row(str(root)))
            if row["phase"] == "complete":
                break
            prep._step_code_index(row)
        row = dict(prep._project_row(str(root)))
        assert row["phase"] == "complete"
        stats = json.loads(row["stats_json"])
        assert "code_index_deferred" not in stats
        assert "code_index_timeout_deferred" not in stats
        assert completed == set(files)
    finally:
        prep.close()
