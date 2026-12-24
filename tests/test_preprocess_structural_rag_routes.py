from __future__ import annotations

from contextlib import closing
import hashlib
import sqlite3
import threading
from pathlib import Path

import pytest
from local_ai_hub.preprocess import ProjectPreprocessor, _ensure_file_refs_revision_tracking
from local_ai_hub.preprocess_rag_routes import step_structural_rag_stage
from test_managed_structural_index import prepared, update, rows, service
from test_rag_structural_store import snapshot


def make_registry(db,svc,legacy):
    p=ProjectPreprocessor.__new__(ProjectPreprocessor)
    p.rag=legacy;p.services=svc;p.cfg={};p.enabled=True;p.deterministic=None
    p._db_lock=threading.RLock();p._step_locks_guard=threading.Lock();p._step_locks={}
    p._yield=lambda:False;p._dirty_paths_pending=lambda root:False
    p._project_phase_allowed=lambda *a:True;p._invalidate_status_cache=lambda:None;p._wake_all=lambda:None
    def connect():
        con=sqlite3.connect(db);con.row_factory=sqlite3.Row;con.execute('PRAGMA foreign_keys=ON');return con
    p._connect=connect
    def write(operation,**kw):
        with closing(connect()) as con,con: return operation(con)
    p._write_retry=write
    with closing(connect()) as con,con:
        con.executescript('''CREATE TABLE IF NOT EXISTS projects(root TEXT PRIMARY KEY,workspace TEXT,paused INTEGER DEFAULT 0,
            status TEXT,phase TEXT,inventory_request_generation INTEGER DEFAULT 1,inventory_completed_generation INTEGER DEFAULT 1,
            updated_at REAL DEFAULT 0,next_check_at REAL DEFAULT 0,force_refresh INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS file_refs(root TEXT,path TEXT,content_hash TEXT,size INTEGER,mtime_ns INTEGER,
            needs_hash INTEGER DEFAULT 0,rag_hash TEXT,PRIMARY KEY(root,path));''')
        _ensure_file_refs_revision_tracking(con,allow_create=True)
    return p


def register(pre,root,files):
    ws=pre.rag.workspace_id(str(root))
    with closing(pre._connect()) as con,con:
        con.execute("INSERT INTO projects(root,workspace,status,phase) VALUES(?,?,'complete','complete')",(str(root),ws))
        for path,raw in files.items():
            (root/path).write_bytes(raw)
            sha=hashlib.sha256(raw).hexdigest()
            con.execute('INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,rag_hash) VALUES(?,?,?,?,?,?)',
                        (str(root),path,sha,len(raw),0,sha))
    return ws


def status(pre,root):
    with closing(pre._connect()) as con:return pre._structural_rag_route(con,str(root))


def stage(pre,root,ws,limit=1):
    return step_structural_rag_stage(pre,str(root),ws,limit=limit)


def stage_request(pre,root):
    result=pre.request_structural_rag_stage(str(root),backend='openvino',device='NPU.0')
    assert result['success'],result
    return result


def finish(pre,root,ws):
    for _ in range(20):
        stage(pre,root,ws)
        state=status(pre,root)
        if state['status']!='pending':return state
    raise AssertionError('stage did not finish in bounded synthetic steps')


def test_stage_bounded_restart_preserves_bge_and_second_root(prepared,tmp_path):
    a,b,store,svc,owner,legacy,legacy_hashes=prepared
    db=tmp_path/'registry.sqlite';pre=make_registry(db,svc,legacy)
    ws=register(pre,a,{'a.py':b'def a(): pass','empty.txt':b''})
    ws_b=register(pre,b,{'b.py':b'def b(): pass'})
    assert update(store,b,'b.py')['success']
    second=rows(store,b,'chunks')
    assert stage(pre,a,ws) is None and status(pre,a) is None
    with closing(pre._connect()) as con:
        assert con.execute("SELECT 1 FROM sqlite_master WHERE name='structural_rag_routes'").fetchone() is None
        original_refs=con.execute('SELECT root,path,rag_hash FROM file_refs ORDER BY root,path').fetchall()
    stage_request(pre,a)
    assert stage(pre,a,ws) is True # bind source revision and target generation
    assert stage(pre,a,ws) is True # one file
    first=status(pre,a);assert first['cursor']=='a.py' and first['target_files']==1,first
    # Simulate the durable target publication finishing just before a worker crash,
    # prior to its cursor commit. Retry from a new registry instance must reuse it.
    assert update(store,a,'empty.txt')['success']
    calls=len(owner.calls)
    restarted=make_registry(db,svc,legacy)
    ready=finish(restarted,a,ws)
    assert ready['status']=='ready' and ready['target_files']==2 and ready['active_profile']=='legacy',ready
    assert ready['target_generation']>0 and ready['target_publication'] and ready['target_space']=='a'*64
    assert len(owner.calls)==calls
    assert store.structural_source_receipts(str(a),workspace=ws,paths=['a.py','empty.txt'])=={
        'a.py':hashlib.sha256((a/'a.py').read_bytes()).hexdigest(),'empty.txt':hashlib.sha256(b'').hexdigest()}
    assert status(restarted,b) is None and rows(store,b,'chunks')==second
    assert snapshot(legacy.db_path.parent)==legacy_hashes
    with closing(restarted._connect()) as con:
        assert con.execute('SELECT root,path,rag_hash FROM file_refs ORDER BY root,path').fetchall()==original_refs


def test_stage_watcher_invalidates_cursor_and_rebuilds_only_changed_source(prepared,tmp_path):
    a,b,store,svc,owner,legacy,legacy_hashes=prepared
    pre=make_registry(tmp_path/'registry.sqlite',svc,legacy)
    ws=register(pre,a,{'a.py':b'old','z.py':b'last'})
    stage_request(pre,a);stage(pre,a,ws);stage(pre,a,ws)
    assert status(pre,a)['cursor']=='a.py'
    (a/'a.py').write_bytes(b'changed source')
    new=hashlib.sha256(b'changed source').hexdigest()
    with closing(pre._connect()) as con,con:
        con.execute('UPDATE file_refs SET content_hash=?,rag_hash=?,size=? WHERE root=? AND path=?',
                    (new,new,14,str(a),'a.py'))
    assert stage(pre,a,ws) is True and status(pre,a)['cursor']==''
    final=finish(pre,a,ws)
    assert final['status']=='ready' and final['target_files']==2 and final['active_profile']=='legacy',final
    assert store.structural_source_receipts(str(a),workspace=ws,paths=['a.py'])=={'a.py':new}
    assert snapshot(legacy.db_path.parent)==legacy_hashes


def test_stage_rejects_bad_receipt_and_never_switches(prepared,tmp_path,monkeypatch):
    a,b,store,svc,owner,legacy,legacy_hashes=prepared
    pre=make_registry(tmp_path/'registry.sqlite',svc,legacy)
    ws=register(pre,a,{'a.py':b'def a(): pass'})
    stage_request(pre,a);stage(pre,a,ws)
    target=pre._structural_rag_staging_store[1]
    actual=target.index_paths_step
    def corrupt(*args,**kwargs):
        result=actual(*args,**kwargs)
        with closing(target._connect()) as con,con:
            con.execute('UPDATE rag_structural_spans SET raw_sha256=? WHERE workspace=?',('f'*64,ws))
        return result
    monkeypatch.setattr(target,'index_paths_step',corrupt)
    assert stage(pre,a,ws) is None
    state=status(pre,a)
    assert state['status']=='error' and state['active_profile']=='legacy' and state['target_files']==0,state
    assert state['error_code']=='structural_target_receipts_invalid'
    assert snapshot(legacy.db_path.parent)==legacy_hashes
    with closing(pre._connect()) as con:
        assert con.execute('SELECT rag_hash FROM file_refs WHERE root=?',(str(a),)).fetchone()[0]==hashlib.sha256(b'def a(): pass').hexdigest()


def test_stage_source_changes_before_publish_never_acknowledges_expected_hash(prepared,tmp_path):
    a,b,store,svc,owner,legacy,legacy_hashes=prepared
    pre=make_registry(tmp_path/'registry.sqlite',svc,legacy)
    assert not pre.request_structural_rag_stage(str(b),backend='openvino',device='NPU.0')['success']
    assert status(pre,b) is None
    ws=register(pre,a,{'a.py':b'old'})
    stage_request(pre,a);stage(pre,a,ws)
    (a/'a.py').write_bytes(b'changed before target publish')
    assert stage(pre,a,ws) is True
    state=status(pre,a)
    assert state['status']=='pending' and state['active_profile']=='legacy' and state['cursor']=='' and state['target_files']==0,state
    with closing(pre._connect()) as con:
        assert con.execute('SELECT phase FROM projects WHERE root=?',(str(a),)).fetchone()[0]=='inventory'
        assert con.execute('SELECT rag_hash FROM file_refs WHERE root=?',(str(a),)).fetchone()[0]==hashlib.sha256(b'old').hexdigest()
    assert snapshot(legacy.db_path.parent)==legacy_hashes
