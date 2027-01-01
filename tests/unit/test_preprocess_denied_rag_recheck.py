import contextlib
import hashlib
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor, _RetryablePreprocessingError
from local_ai_hub.preprocess_state import project_registration
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("request_kind", [
    "content", "ordinary", "backend_busy", "late_phase", "late_pause", "late_retry", "late_generation",
])
def test_denied_rag_preserves_inventory_recheck(tmp_path, monkeypatch, request_kind):
    root_path = tmp_path / "project"
    root_path.mkdir()
    raw = b"def fixture(): return 1\n"
    (root_path / "pending.py").write_bytes(raw)
    root = str(root_path)
    digest = hashlib.sha256(raw).hexdigest()
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": False, "rag_files_per_step": 1},
    }
    pre = ProjectPreprocessor(
        config, None, None,
        SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
        None, RepositoryTools(config),
    )
    now = time.time()
    try:
        with contextlib.closing(pre._connect()) as con, con:
            con.execute(
                """INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,
                   registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source,
                   inventory_request_generation,inventory_completed_generation,stats_json)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (root, "fixture-workspace", "running", "rag", 1, 0,
                 now, now, 0, 0, 0, "test", 1, 1, "{}"),
            )
            con.execute(
                """INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,generation,updated_at)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (root, "pending.py", digest, len(raw), 1, 0, 1, now),
            )
        row = dict(pre._project_row(root))
        monkeypatch.setattr(pre, "_yield", lambda: False)
        monkeypatch.setattr(pre, "_audit_rag_sync_batch", lambda *a, **kw: False)
        monkeypatch.setattr(pre, "_rag_reindex_paths", lambda *a, **kw: [])

        def denied(*args, **kwargs):
            assert kwargs["paths"] == ["pending.py"]
            assert pre.request_project_inventory(root, content_recheck=request_kind != "ordinary")
            if request_kind == "backend_busy":
                return {"success": False, "retryable": True, "error_code": "backend_busy",
                        "operation_not_started": True, "retry_after_seconds": 10}
            return {"success": False, "retryable": True, "error_code": "gpu_reserved",
                    "gpu_admission_reason": "gpu_capacity_lease_blocked", "operation_not_started": True}

        pre.rag = SimpleNamespace(index_paths_step=denied)
        with pytest.raises(_RetryablePreprocessingError) as error:
            pre._step_rag(row)
        assert error.value.retry_after_seconds == 10
        replacements = {
            "late_phase": "phase='hash',status='queued',retry_after=0",
            "late_pause": "status='paused',paused=1",
            "late_retry": "status='waiting',retry_after=9999999999",
            "late_generation": "inventory_completed_generation=2,generation=2",
        }
        if request_kind in replacements:
            real_set = pre._set_project
            replaced = []

            def replace_phase(*args, **kwargs):
                with contextlib.closing(pre._connect()) as con, con:
                    con.execute(f"UPDATE projects SET {replacements[request_kind]} WHERE root=?", (root,))
                    replaced.append(dict(con.execute("SELECT * FROM projects WHERE root=?", (root,)).fetchone()))
                return real_set(*args, **kwargs)

            monkeypatch.setattr(pre, "_set_project", replace_phase)
        before = time.time()
        pre._defer_project_step(root, error.value, 0.1, project_registration(row))
        after = time.time()
        current = dict(pre._project_row(root))
        with contextlib.closing(pre._connect()) as con:
            ref = con.execute("SELECT needs_hash,rag_hash FROM file_refs WHERE root=?", (root,)).fetchone()
        assert ref["needs_hash"] == 0 and not ref["rag_hash"]
        if request_kind in replacements:
            assert replaced == [current]
        else:
            assert current["inventory_request_generation"] == 2
            assert current["inventory_content_recheck_generation"] == (0 if request_kind == "ordinary" else 2)
            assert current["phase"] == ("inventory" if request_kind == "content" else "rag")
            assert current["status"] == "waiting"
            assert before + 10 <= current["retry_after"] <= after + 10
            if request_kind == "content":
                # First CPU selection after restart runs durable request
                # recovery. It must not turn an undelivered batch into a
                # successful one or clear the recorded retry deadline.
                pre.close()
                pre = ProjectPreprocessor(
                    config, None, None,
                    SimpleNamespace(background_allowed=lambda: False, foreground_busy=lambda: False),
                    None, RepositoryTools(config),
                )
                assert pre._next_cpu_project(cpu_index_only=True) is None
                assert pre._project_row(root)["retry_after"] == current["retry_after"]
                monkeypatch.setattr("local_ai_hub.preprocess.time.time", lambda: after + 11)
                selected = pre._next_cpu_project(cpu_index_only=True)
                assert selected is not None and selected["phase"] == "inventory"
    finally:
        pre.close()
