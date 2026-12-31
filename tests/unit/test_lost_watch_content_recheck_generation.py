import hashlib
import os
import sqlite3

import pytest
from contextlib import closing
from unittest.mock import MagicMock

from local_ai_hub.preprocess import ProjectPreprocessor, _RetryablePreprocessingError
from local_ai_hub.repo_tools import RepositoryTools


def _prep(tmp_path, *, create=True):
    root=tmp_path/'repo';root.mkdir(exist_ok=True)
    cfg={'server':{'state_dir':str(tmp_path/'state')},'preprocessing':{'enabled':False}}
    repo=RepositoryTools(cfg);rag=MagicMock();rag.workspace_id.return_value='workspace'
    prep=ProjectPreprocessor(cfg,services=MagicMock(),rag=rag,scheduler=MagicMock(),runtime=MagicMock(),repo_tools=repo)
    prep.enabled=True;prep._yield=lambda:False
    if create:assert prep.register(str(root))['success']
    return root,prep


def _row(prep,root):
    with closing(prep._connect()) as con:
        return dict(con.execute('SELECT * FROM projects WHERE root=?',(str(root),)).fetchone())


def _hash_all(prep,root):
    while True:
        with closing(prep._connect()) as con:
            pending=con.execute('SELECT COUNT(*) FROM file_refs WHERE root=? AND needs_hash=1',(str(root),)).fetchone()[0]
        if not pending:return
        assert prep._step_hash(_row(prep,root))


def _refs(prep,root):
    with closing(prep._connect()) as con:
        return {r['path']:dict(r) for r in con.execute('SELECT * FROM file_refs WHERE root=?',(str(root),)).fetchall()}


def _seed(prep,root):
    for name in ('a.py','b.py'):(root/name).write_text('value = 1\n',encoding='utf-8')
    assert prep._step_inventory(_row(prep,root));_hash_all(prep,root)
    with closing(prep._connect()) as con:
        con.execute("UPDATE file_refs SET card_key='existing-card',rag_hash=content_hash WHERE root=?",(str(root),))
        con.commit()
    prep._set_project(str(root),status='complete',phase='complete',last_complete_at=1,force_refresh=0)
    return _refs(prep,root)


def test_known_lost_event_hashes_same_stat_changed_and_preserves_unchanged_cards(tmp_path):
    root,prep=_prep(tmp_path)
    try:
        before=_seed(prep,root);generation=_row(prep,root)['generation'];a=root/'a.py';st=a.stat();a.write_text('value = 2\n',encoding='utf-8');os.utime(a,ns=(st.st_atime_ns,st.st_mtime_ns));assert a.stat().st_size==st.st_size and a.stat().st_mtime_ns==st.st_mtime_ns
        assert prep.request_project_inventory(str(root),content_recheck=True)
        asked=_row(prep,root)
        assert asked['inventory_content_recheck_generation']==asked['inventory_request_generation']>asked['inventory_completed_generation'] and asked['force_refresh']==0
        assert prep._step_inventory(asked)
        marked=_row(prep,root)
        assert marked['inventory_completed_generation']==asked['inventory_request_generation'] and marked['force_refresh']==0 and marked['generation']==generation
        assert all(r['needs_hash']==1 for r in _refs(prep,root).values())
        _hash_all(prep,root);after=_refs(prep,root)
        assert after['a.py']['content_hash']==hashlib.sha256(a.read_bytes()).hexdigest()!=before['a.py']['content_hash']
        assert after['a.py']['card_key'] is None and after['a.py']['rag_hash']==before['a.py']['content_hash']
        assert after['b.py']['content_hash']==before['b.py']['content_hash'] and after['b.py']['card_key']==before['b.py']['card_key'] and after['b.py']['rag_hash']==before['b.py']['rag_hash']
        assert all(r['needs_hash']==0 for r in after.values())
        # A later ordinary metadata request does not rehash all refs again.
        assert prep.request_project_inventory(str(root))
        assert prep._step(_row(prep,root));assert prep._step_inventory(_row(prep,root))
        assert all(r['needs_hash']==0 for r in _refs(prep,root).values())
        assert _row(prep,root)['force_refresh']==0
    finally:prep.close()


def test_hash_reconciles_file_replaced_by_directory_before_read(tmp_path):
    root, prep = _prep(tmp_path)
    try:
        source = root / "entry.py"
        source.write_text("before = 1\n", encoding="utf-8")
        assert prep._step_inventory(_row(prep, root))
        source.unlink()
        source.mkdir()
        (source / "inner.py").write_text("after = 2\n", encoding="utf-8")
        assert prep._step_hash(_row(prep, root)) is False
        queued = _row(prep, root)
        assert queued["phase"] == "inventory" and not queued["retry_after"]
        assert queued["inventory_request_generation"] > queued["inventory_completed_generation"]
        assert prep._step_inventory(queued)
        _hash_all(prep, root)
        assert set(_refs(prep, root)) == {"entry.py/inner.py"}
    finally:
        prep.close()


@pytest.mark.parametrize("error", [PermissionError, FileNotFoundError])
def test_hash_read_failure_keeps_pending_refs(tmp_path, monkeypatch, error):
    root, prep = _prep(tmp_path)
    try:
        _seed(prep, root)
        assert prep.request_project_inventory(str(root), content_recheck=True)
        assert prep._step_inventory(_row(prep, root))

        def fail_hash(path):
            raise error("injected read failure")

        with monkeypatch.context() as patch:
            patch.setattr(prep.repo_tools, "_hash_file_only", fail_hash)
            if error is FileNotFoundError:
                assert prep._step_hash(_row(prep, root)) is False
                queued = _row(prep, root)
                assert (queued["phase"], queued["status"]) == ("inventory", "queued")
                assert queued["last_error"] == "source_path_missing"
                assert not queued["retry_after"]
            else:
                with pytest.raises(_RetryablePreprocessingError):
                    prep._step_hash(_row(prep, root))
        assert all(ref["needs_hash"] == 1 for ref in _refs(prep, root).values())
        if error is FileNotFoundError:
            row = _row(prep, root)
            assert row["inventory_request_generation"] > row["inventory_completed_generation"]
            assert prep._step_inventory(row)
        _hash_all(prep, root)
        assert all(ref["needs_hash"] == 0 for ref in _refs(prep, root).values())
    finally:
        prep.close()


def test_pending_metadata_request_preserves_same_stat_watcher_edit(tmp_path):
    root, prep = _prep(tmp_path)
    try:
        before = _seed(prep, root)
        prep._background_work_allowed = lambda: True
        path = root / "a.py"
        stat = path.stat()
        path.write_text("value = 2\n", encoding="utf-8")
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        assert path.stat().st_size == stat.st_size
        assert path.stat().st_mtime_ns == stat.st_mtime_ns
        assert prep.notify_path_changed(str(path), root_hint=str(root), watcher_event="modified")
        assert prep.request_project_inventory(str(root))
        assert prep._step_inventory(_row(prep, root))
        _hash_all(prep, root)
        after = _refs(prep, root)
        assert after["a.py"]["content_hash"] == hashlib.sha256(path.read_bytes()).hexdigest()
        assert after["a.py"]["content_hash"] != before["a.py"]["content_hash"]
        assert after["b.py"]["content_hash"] == before["b.py"]["content_hash"]
        assert after["b.py"]["card_key"] == before["b.py"]["card_key"]
    finally:
        prep.close()


def test_failed_full_inventory_preserves_consumed_watcher_evidence(tmp_path, monkeypatch):
    root, prep = _prep(tmp_path)
    try:
        _seed(prep, root)
        prep._background_work_allowed = lambda: True
        assert prep.notify_path_changed(str(root / "a.py"), root_hint=str(root), watcher_event="modified")
        assert prep.request_project_inventory(str(root))
        monkeypatch.setattr(prep.repo_tools, "file_inventory",
                            lambda *args, **kwargs: {"success": True, "complete": False})
        assert not prep._step_inventory(_row(prep, root))
        assert prep._missed_watch_events.get(str(root), 0) > 0
        assert str(root) in prep._missed_watch_content
    finally:
        prep.close()


def test_generic_pending_redirect_does_not_turn_into_force_all(tmp_path):
    root,prep=_prep(tmp_path)
    try:
        _seed(prep,root);prep._set_project(str(root),status='running',phase='lexical',force_refresh=0)
        assert prep.request_project_inventory(str(root));assert prep._step(_row(prep,root))
        redirected=_row(prep,root)
        assert redirected['phase']=='inventory' and redirected['force_refresh']==0 and redirected['inventory_content_recheck_generation']==0
        assert prep._step_inventory(redirected)
        assert all(r['needs_hash']==0 for r in _refs(prep,root).values())
    finally:prep.close()


def test_manual_force_request_during_older_inventory_is_not_overwritten(tmp_path,monkeypatch):
    root,prep=_prep(tmp_path)
    try:
        _seed(prep,root);prep._set_project(str(root),phase='inventory',status='running',force_refresh=0)
        old=prep.repo_tools.file_inventory
        def request_force(*args,**kwargs):
            result=old(*args,**kwargs)
            assert prep.register(str(root),force=True)['success']
            return result
        monkeypatch.setattr(prep.repo_tools,'file_inventory',request_force)
        assert prep._step_inventory(_row(prep,root))
        after=_row(prep,root)
        assert after['inventory_request_generation']>after['inventory_completed_generation'] and after['force_refresh']==1
    finally:prep.close()


def test_old_db_one_additive_recheck_column_preserves_registry_and_refs(tmp_path):
    root,prep=_prep(tmp_path);path=prep.db_path
    try:before=_seed(prep,root);project_before=_row(prep,root)
    finally:prep.close()
    with closing(sqlite3.connect(path)) as con:
        con.execute('ALTER TABLE projects DROP COLUMN inventory_content_recheck_generation');con.commit()
    root,reopened=_prep(tmp_path,create=False)
    try:
        after=_row(reopened,root)
        assert after['inventory_content_recheck_generation'] == 0
        # Startup schedules a metadata refresh while retaining the registry.
        assert after['status'] == 'queued' and after['phase'] == 'inventory'
        assert after['inventory_request_generation'] > project_before['inventory_request_generation']
        refresh_fields = {'inventory_content_recheck_generation', 'status', 'phase',
                          'inventory_request_generation', 'next_check_at', 'updated_at'}
        assert {k: v for k, v in after.items() if k not in refresh_fields} == {
            k: v for k, v in project_before.items() if k not in refresh_fields
        }
        assert _refs(reopened,root)==before
        with closing(reopened._connect()) as con:
            assert len([r for r in con.execute('PRAGMA table_info(projects)') if r[1]=='inventory_content_recheck_generation'])==1
    finally:reopened.close()


def test_failed_recheck_then_generic_request_preserves_stronger_pending_marker(tmp_path,monkeypatch):
    root,prep=_prep(tmp_path)
    try:
        writer=prep._write_retry
        monkeypatch.setattr(prep,'_write_retry',lambda *a,**k: (_ for _ in ()).throw(RuntimeError('synthetic unavailable')))
        assert not prep.request_project_inventory(str(root),content_recheck=True)
        assert prep._pending_inventory_requests[str(root)]==1 and prep._pending_inventory_rechecks[str(root)]==1
        monkeypatch.setattr(prep,'_write_retry',writer)
        assert prep.request_project_inventory(str(root))
        row=_row(prep,root)
        assert row['inventory_content_recheck_generation']==row['inventory_request_generation']==1 and row['force_refresh']==0
        assert not prep._pending_inventory_requests and not prep._pending_inventory_rechecks
    finally:prep.close()


def test_new_failed_recheck_during_scheduler_commit_keeps_exact_pending_suffix(tmp_path,monkeypatch):
    import threading
    root,prep=_prep(tmp_path)
    try:
        writer=prep._write_retry
        unavailable=lambda *a,**k: (_ for _ in ()).throw(RuntimeError('synthetic unavailable'))
        monkeypatch.setattr(prep,'_write_retry',unavailable)
        assert not prep.request_project_inventory(str(root),content_recheck=True)
        committed=threading.Event();new_failed=threading.Event();errors=[]
        def racer():
            try:
                assert committed.wait(2)
                monkeypatch.setattr(prep,'_write_retry',unavailable)
                assert not prep.request_project_inventory(str(root),content_recheck=True)
            except BaseException as exc:errors.append(exc)
            finally:new_failed.set()
        worker=threading.Thread(target=racer,daemon=True);worker.start()
        def interleave(operation,**kwargs):
            result=writer(operation,**kwargs);committed.set();assert new_failed.wait(2);return result
        monkeypatch.setattr(prep,'_write_retry',interleave)
        prep._next_cpu_project();worker.join(2);assert not errors and not worker.is_alive()
        row=_row(prep,root)
        assert row['inventory_content_recheck_generation']==row['inventory_request_generation']==1
        assert prep._pending_inventory_requests[str(root)]==prep._pending_inventory_rechecks[str(root)]==1
        monkeypatch.setattr(prep,'_write_retry',writer)
        prep._next_cpu_project();row=_row(prep,root)
        assert row['inventory_content_recheck_generation']==row['inventory_request_generation']==2
        assert not prep._pending_inventory_requests and not prep._pending_inventory_rechecks and row['force_refresh']==0
    finally:prep.close()
