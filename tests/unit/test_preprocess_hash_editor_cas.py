from contextlib import closing
import hashlib

import pytest
from test_preprocess_inventory_project_policy_drift import _prep, _row, _refs


def _reference(prep, root, path='public.py'):
    return next((r for r in _refs(prep, root) if r['path'] == path), None)


def _source_row(prep, root, path='public.py'):
    with closing(prep._connect()) as con:
        row = con.execute('SELECT content_hash,text FROM source_index WHERE root=? AND path=?',(str(root),path)).fetchone()
        fts = con.execute('SELECT content FROM source_fts WHERE root=? AND path=?',(str(root),path)).fetchone()
        return tuple(row) if row else None, fts[0] if fts else None


def _handoff(prep, monkeypatch, change):
    pool = prep._hash_pool()
    class Handoff:
        def map(self, fn, items):
            results = list(pool.map(fn, items))
            change()
            return results
    monkeypatch.setattr(prep, '_hash_pool', lambda: Handoff())
    return pool


@pytest.mark.parametrize('deferred',[False,True])
def test_hash_cannot_overwrite_actual_newer_editor_update(tmp_path, monkeypatch, deferred):
    root, prep = _prep(tmp_path)
    try:
        assert prep._step_inventory(_row(prep,root))
        file = root/'public.py'; old = hashlib.sha256(file.read_bytes()).hexdigest()
        received = {}; progress=[]
        monkeypatch.setattr(prep, '_record_progress', lambda r,n: progress.append((r,n)))
        before_count = prep._stats.get('hashed_files',0)
        def editor():
            file.write_text('public_fixture = 883\n',encoding='utf-8')
            update = prep.fast_update_file(str(root),'public.py',defer_derived=deferred)
            assert update['success'] and update['content_hash'] != old
            received['ref'] = _reference(prep,root)
            received['source'] = _source_row(prep,root)
            received['item'] = prep.ingest_cache.get('public.py',root=str(root),content_hash=update['content_hash'])
        pool = _handoff(prep,monkeypatch,editor)
        assert prep._step_hash(_row(prep,root))
        assert _reference(prep,root) == received['ref']
        assert _reference(prep,root)['needs_hash'] == int(deferred)
        assert _source_row(prep,root) == received['source']
        assert prep.ingest_cache.get('public.py',root=str(root),content_hash=received['ref']['content_hash']) is received['item']
        other = _reference(prep,root,'private/sensitive.py')
        assert other['needs_hash'] == 0 and other['content_hash'] == hashlib.sha256((root/'private/sensitive.py').read_bytes()).hexdigest()
        assert prep._stats.get('hashed_files',0) - before_count == 1
        assert progress == [(str(root),1)]
        monkeypatch.setattr(prep,'_hash_pool',lambda:pool)
        if deferred:
            assert prep._step_hash(_row(prep,root))
            assert _reference(prep,root)['needs_hash'] == 0
            assert _reference(prep,root)['content_hash'] == received['ref']['content_hash']
    finally:prep.close()


def test_deleted_ref_is_not_counted_or_relinked(tmp_path,monkeypatch):
    root,prep=_prep(tmp_path)
    try:
        assert prep._step_inventory(_row(prep,root)); progress=[]
        monkeypatch.setattr(prep,'_record_progress',lambda r,n:progress.append(n))
        def delete():
            with closing(prep._connect()) as con,con:
                con.execute('DELETE FROM file_refs WHERE root=? AND path=?',(str(root),'public.py'))
        _handoff(prep,monkeypatch,delete)
        assert prep._step_hash(_row(prep,root))
        assert _reference(prep,root) is None and _source_row(prep,root)==(None,None)
        assert progress == [1]
        assert prep._stats.get('hashed_files') == 1
    finally:prep.close()


def test_same_ref_fields_replaced_with_newer_generation_or_timestamp(tmp_path,monkeypatch):
    root,prep=_prep(tmp_path)
    try:
        assert prep._step_inventory(_row(prep,root)); captured={}
        def recreate():
            with closing(prep._connect()) as con,con:
                con.execute('UPDATE file_refs SET generation=generation+1,updated_at=updated_at+1 WHERE root=? AND path=?',(str(root),'public.py'))
            captured['ref']=_reference(prep,root)
        _handoff(prep,monkeypatch,recreate)
        assert prep._step_hash(_row(prep,root))
        assert _reference(prep,root)==captured['ref'] and _reference(prep,root)['needs_hash']==1
        assert prep._stats.get('hashed_files')==1
    finally:prep.close()


@pytest.mark.parametrize('transition',['registration','generation','inventory_request'])
def test_stale_root_lifetime_or_durable_inventory_request_cannot_publish(tmp_path,monkeypatch,transition):
    root,prep=_prep(tmp_path)
    try:
        assert prep._step_inventory(_row(prep,root)); previous=_refs(prep,root); old=_row(prep,root); progress=[]
        monkeypatch.setattr(prep,'_record_progress',lambda r,n:progress.append(n))
        def replace():
            if transition=='inventory_request':
                assert prep.request_project_inventory(str(root))
            else:
                column='registered_at' if transition=='registration' else 'generation'
                with closing(prep._connect()) as con,con:
                    con.execute(f'UPDATE projects SET {column}={column}+1 WHERE root=?',(str(root),))
        _handoff(prep,monkeypatch,replace)
        assert not prep._step_hash(old)
        assert _refs(prep,root)==previous and progress==[]
        assert prep._stats.get('hashed_files',0)==0
    finally:prep.close()


def test_new_request_during_hash_keeps_completed_snapshot_publishable(tmp_path, monkeypatch):
    root, prep = _prep(tmp_path)
    try:
        assert prep.request_project_inventory(str(root))
        assert prep._step_inventory(_row(prep, root))
        snapshot = _row(prep, root)
        completed = snapshot["inventory_completed_generation"]
        assert completed > 0 and completed == snapshot["inventory_request_generation"]
        _handoff(prep, monkeypatch, lambda: prep.request_project_inventory(str(root), content_recheck=True))
        assert prep._step_hash(snapshot)
        current = _row(prep, root)
        assert current["inventory_completed_generation"] == completed
        assert current["inventory_request_generation"] == completed + 1
        assert current["inventory_content_recheck_generation"] == completed + 1
        assert all(not ref["needs_hash"] and ref["content_hash"] for ref in _refs(prep, root))
        assert prep._step_hash(current)
        assert _row(prep, root)["phase"] == "code_index"
    finally:
        prep.close()


def test_empty_batch_cannot_advance_past_new_pending_hash(tmp_path,monkeypatch):
    root,prep=_prep(tmp_path)
    try:
        assert prep._step_inventory(_row(prep,root)); assert prep._step_hash(_row(prep,root))
        before=_row(prep,root); assert before['phase']=='hash'
        writer=prep._write_retry; seen=[]
        def race(operation,**kwargs):
            if not seen:
                seen.append(True)
                with closing(prep._connect()) as con,con:
                    con.execute('UPDATE file_refs SET needs_hash=1 WHERE root=? AND path=?',(str(root),'public.py'))
            return writer(operation,**kwargs)
        monkeypatch.setattr(prep,'_write_retry',race)
        assert not prep._step_hash(before)
        assert _row(prep,root)['phase']=='hash' and _reference(prep,root)['needs_hash']==1 and seen
    finally:prep.close()


def test_stable_batch_and_empty_transition_retain_ordinary_behavior(tmp_path):
    root,prep=_prep(tmp_path)
    try:
        assert prep._step_inventory(_row(prep,root))
        assert prep._step_hash(_row(prep,root))
        assert all(r['needs_hash']==0 and len(r['content_hash'])==64 for r in _refs(prep,root))
        assert prep._stats.get('hashed_files')==2
        assert prep._step_hash(_row(prep,root))
        assert _row(prep,root)['phase']=='code_index'
    finally:prep.close()


@pytest.mark.parametrize('missing',[False,True])
def test_old_scheduler_registration_is_rejected_before_hash_read(tmp_path,monkeypatch,missing):
    root,prep=_prep(tmp_path)
    try:
        assert prep._step_inventory(_row(prep,root)); old=_row(prep,root); prior=_refs(prep,root)
        with closing(prep._connect()) as con,con:
            if missing:
                con.execute('DELETE FROM projects WHERE root=?',(str(root),))
            else:
                con.execute('UPDATE projects SET registered_at=registered_at+1 WHERE root=?',(str(root),))
        calls=[]
        reader=prep.repo_tools._hash_file_only
        monkeypatch.setattr(prep.repo_tools,'_hash_file_only',lambda path:(calls.append(path),reader(path))[1])
        assert not prep._step_hash(old)
        assert calls==[] and _refs(prep,root)==prior
    finally:prep.close()
