from __future__ import annotations

from contextlib import closing
import hashlib
import sqlite3
import threading
from pathlib import Path

import pytest
from local_ai_hub.preprocess import ProjectPreprocessor, _ensure_file_refs_revision_tracking
from local_ai_hub.preprocess_rag_routes import step_structural_rag_stage
from test_managed_structural_index import prepared as structural_stores, update, rows, service
from test_rag_structural_store import snapshot


def test_structural_fixture_does_not_authorize_production_dispatch(structural_stores):
    _, _, _, svc, owner, legacy, _ = structural_stores
    assert legacy._embedding_document_route("und")[1] is None
    result = svc.embed(["test"], _selected_embedder=owner)
    assert result["error_code"] == "nomic_only_embedding_required"
    assert result["operation_not_started"] and not owner.calls


@pytest.fixture
def prepared(structural_stores, monkeypatch):
    from local_ai_hub import embedding_contracts
    from local_ai_hub import model_capability_matrix

    # These synthetic legacy and structural indexes exercise publication only.
    # Neither model is eligible for the production Nomic selector.
    def fixture_route(config, *, operation, language=None):
        models = config["models"]
        if models["embedding"] not in ("BAAI/bge-small-en-v1.5", embedding_contracts._E5_MODEL):
            return None
        return {"operation": operation, "language": language or "und",
                "model": models["embedding"], "backend": models["embedding_backend"],
                "device": models["embedding_device"], "model_revision": models.get("embedding_revision"),
                "model_digest": models.get("embedding_digest") or models.get("embedding_sha256")}

    monkeypatch.setattr(model_capability_matrix, "current_embedding_retrieval_route", fixture_route)

    _, _, _, svc, owner, _, _ = structural_stores

    def fixture_embed(texts, *, _selected_embedder, **options):
        assert _selected_embedder is owner
        return owner.encode(texts, **options)

    monkeypatch.setattr(svc, "embed", fixture_embed)
    return structural_stores


def make_registry(db,svc,legacy):
    p=ProjectPreprocessor.__new__(ProjectPreprocessor)
    p.rag=legacy;p.services=svc;p.cfg={};p.enabled=True;p.deterministic=None
    p._db_lock=threading.RLock();p._step_locks_guard=threading.Lock();p._step_locks={}
    p._yield=lambda:False;p._dirty_paths_pending=lambda root:False
    p._project_phase_allowed=lambda *a:True;p._invalidate_status_cache=lambda:None;p._wake_all=lambda:None
    def connect(**_options):
        con=sqlite3.connect(db);con.row_factory=sqlite3.Row;con.execute('PRAGMA foreign_keys=ON');return con
    p._connect=connect
    def write(operation,**kw):
        with closing(connect()) as con,con: return operation(con)
    p._write_retry=write
    with closing(connect()) as con,con:
        con.executescript('''CREATE TABLE IF NOT EXISTS projects(root TEXT PRIMARY KEY,workspace TEXT,paused INTEGER DEFAULT 0,
            status TEXT,phase TEXT,inventory_request_generation INTEGER DEFAULT 1,inventory_completed_generation INTEGER DEFAULT 1,
            updated_at REAL DEFAULT 0,next_check_at REAL DEFAULT 0,force_refresh INTEGER DEFAULT 0,
            stats_json TEXT DEFAULT '{}',last_error TEXT);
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


def seed_complete_legacy(legacy, root, ws, files):
    """Synthetic old committed BGE publication, no native model invocation."""
    from local_ai_hub.cache import stable_hash
    from local_ai_hub.rag_chunking import _serialize_embedding
    language,route=legacy._embedding_document_route('und')
    assert route is not None,legacy.config['models']
    route_id=legacy._document_route_id(route)
    with closing(legacy._connect()) as con,con:
        con.execute('INSERT INTO rag_meta(key,value) VALUES(?,?)',
                    (legacy._workspace_root_identity_key(ws),legacy._project_root_identity(str(root))))
        legacy._store_workspace_embedding_space(con,ws,'b'*64)
        for path,raw in files.items():
            sha1=hashlib.sha1(raw,usedforsecurity=False).hexdigest()
            fh=stable_hash({'content_hash':sha1,'language':language,'route_id':route_id})
            count=int(bool(raw.strip()))
            con.execute('INSERT INTO files VALUES(?,?,?,?,?,?,?,?,?)',(ws,path,0,len(raw),fh,sha1,language,route_id,count))
            con.execute('INSERT INTO project_file_owners VALUES(?,?,?)',(ws,str(root),path))
            if count:
                con.execute('INSERT INTO chunks VALUES(?,?,?,?,?,?,?)',(ws,path,0,sha1,raw.decode(),_serialize_embedding([1.0]+[0.0]*383),'b'*64))
                legacy._insert_chunk_fts_rows(con,[(ws,path,0,raw.decode())])
        legacy._bump_workspace_index_generation(con,ws)
    assert legacy.indexed_paths(workspace=ws,paths=list(files))=={path for path,raw in files.items() if raw.strip()}


def setup_activation(prepared,tmp_path):
    a,b,store,svc,owner,legacy,_=prepared
    pre=make_registry(tmp_path/'registry.sqlite',svc,legacy)
    files={'a.py':b'def a(): pass','empty.txt':b''}
    ws=register(pre,a,files)
    files_b={'b.py':b'def b(): pass'}
    ws_b=register(pre,b,files_b)
    seed_complete_legacy(legacy,a,ws,files)
    seed_complete_legacy(legacy,b,ws_b,files_b)
    assert update(store,b,'b.py')['success']
    request=stage_request(pre,a)
    assert finish(pre,a,ws)['status']=='ready'
    return a,b,store,svc,owner,legacy,pre,ws,request['request_id']


def test_activation_atomic_pointer_and_rollback_after_restart(prepared,tmp_path,monkeypatch):
    a,b,store,svc,owner,legacy,pre,ws,request=setup_activation(prepared,tmp_path)
    old=snapshot(legacy.db_path.parent);other=rows(store,b,'chunks')
    calls=len(owner.calls)
    import local_ai_hub.rag_structural_index as source_index
    original=source_index._read_source;reads=[]
    def counted(root,path):reads.append(path);return original(root,path)
    monkeypatch.setattr(source_index,'_read_source',counted)
    success=pre.commit_structural_rag_activation(str(a),request_id=request)
    assert success['success'] and success['active_profile']=='structural_e5' and success['route_epoch']==1,success
    state=status(pre,a)
    assert state['legacy_generation']==1 and state['legacy_publication'] and state['legacy_space']=='b'*64
    assert len(reads)==2 and len(owner.calls)==calls
    assert snapshot(legacy.db_path.parent)==old and rows(store,b,'chunks')==other and status(pre,b) is None
    reopened=make_registry(tmp_path/'registry.sqlite',svc,legacy)
    assert status(reopened,a)['active_profile']=='structural_e5'
    rollback=reopened.rollback_structural_rag_activation(str(a),request_id=request)
    assert rollback['success'] and rollback['active_profile']=='legacy' and rollback['route_epoch']==2,rollback
    assert status(reopened,a)['error_code']=='structural_route_rolled_back' and stage(reopened,a,ws) is None
    assert len(reads)==4 and len(owner.calls)==calls and snapshot(legacy.db_path.parent)==old and rows(store,b,'chunks')==other


def test_activation_changed_current_source_refuses_without_pointer_write(prepared,tmp_path):
    a,b,store,svc,owner,legacy,pre,ws,request=setup_activation(prepared,tmp_path)
    old=snapshot(legacy.db_path.parent)
    (a/'a.py').write_bytes(b'changed without watcher')
    failed=pre.commit_structural_rag_activation(str(a),request_id=request)
    assert not failed['success'] and status(pre,a)['active_profile']=='legacy' and status(pre,a)['route_epoch']==0,failed
    assert snapshot(legacy.db_path.parent)==old


def test_activation_corrupt_target_refuses_and_source_changed_rollback_fails(prepared,tmp_path):
    a,b,store,svc,owner,legacy,pre,ws,request=setup_activation(prepared,tmp_path)
    with closing(store._connect()) as con,con:
        old=con.execute('SELECT raw_sha256 FROM rag_structural_spans WHERE workspace=?',(ws,)).fetchone()[0]
        con.execute('UPDATE rag_structural_spans SET raw_sha256=? WHERE workspace=?',('f'*64,ws))
    assert not pre.commit_structural_rag_activation(str(a),request_id=request)['success'] and status(pre,a)['active_profile']=='legacy'
    with closing(store._connect()) as con,con:
        con.execute('UPDATE rag_structural_spans SET raw_sha256=? WHERE workspace=?',(old,ws))
    success=pre.commit_structural_rag_activation(str(a),request_id=request)
    assert success['success'],success
    (a/'a.py').write_bytes(b'changed after activation')
    with closing(pre._connect()) as con,con:
        con.execute('UPDATE file_refs SET content_hash=?,rag_hash=? WHERE root=? AND path=?',('a'*64,'a'*64,str(a),'a.py'))
    rollback=pre.rollback_structural_rag_activation(str(a),request_id=request)
    assert not rollback['success'] and rollback['error_code']=='structural_rollback_rebuild_required'
    assert status(pre,a)['active_profile']=='structural_e5' and status(pre,a)['route_epoch']==1


def test_activation_lost_ack_uses_single_durable_readback(prepared,tmp_path,monkeypatch):
    a,b,store,svc,owner,legacy,pre,ws,request=setup_activation(prepared,tmp_path)
    write=pre._write_retry;calls=[]
    def lost_ack(operation,**kw):
        calls.append(operation)
        result=write(operation,**kw)
        raise RuntimeError('synthetic acknowledgement lost after commit')
    monkeypatch.setattr(pre,'_write_retry',lost_ack)
    result=pre.commit_structural_rag_activation(str(a),request_id=request)
    assert result['success'] and result['recovered_readback'] and len(calls)==1,result
    assert status(pre,a)['active_profile']=='structural_e5' and status(pre,a)['route_epoch']==1


@pytest.mark.parametrize("stats,error", [
    ('{"inventory_size_gap":true}', None),
    ('{}', 'inventory_incomplete:oversized_file'),
    ('{"inventory_size_gap":0}', None),
    ('{', None),
    ('[]', None),
])
def test_partial_inventory_blocks_ready_reuse_and_activation(prepared, tmp_path, stats, error):
    from local_ai_hub.preprocess_rag_routes import structural_rag_request_status

    a, _, _, _, owner, _, pre, ws, request = setup_activation(prepared, tmp_path)
    calls = len(owner.calls)
    with closing(pre._connect()) as con, con:
        con.execute("UPDATE projects SET stats_json=?,last_error=? WHERE root=?", (stats, error, str(a)))
        current = structural_rag_request_status(pre, con, str(a), ws)
    result = pre.commit_structural_rag_activation(str(a), request_id=request)
    assert not result["success"]
    assert current["readiness"] == "stale" and not current["source_revision_current"]
    assert status(pre, a)["active_profile"] == "legacy"
    replacement = stage_request(pre, a)
    assert replacement["request_id"] != request and replacement["status"] == "pending"
    assert stage(pre, a, ws) is None and len(owner.calls) == calls
    with closing(pre._connect()) as con, con:
        con.execute("UPDATE projects SET stats_json='{}',last_error=NULL WHERE root=?", (str(a),))
    assert finish(pre, a, ws)["status"] == "ready"


@pytest.mark.parametrize("mutation", [
    "UPDATE file_refs SET mtime_ns=mtime_ns+1 WHERE root=? AND path='a.py'",
    """UPDATE projects SET stats_json='{"inventory_size_gap":true}' WHERE root=?""",
])
def test_activation_compare_and_swap_rejects_inventory_race(prepared,tmp_path,monkeypatch,mutation):
    a,b,store,svc,owner,legacy,pre,ws,request=setup_activation(prepared,tmp_path)
    old=snapshot(legacy.db_path.parent);write=pre._write_retry
    def race(operation,**kw):
        with closing(pre._connect()) as con,con:
            con.execute(mutation, (str(a),))
        return write(operation,**kw)
    monkeypatch.setattr(pre,'_write_retry',race)
    result=pre.commit_structural_rag_activation(str(a),request_id=request)
    assert not result['success'] and result['error_code']=='structural_source_or_publication_changed',result
    assert status(pre,a)['active_profile']=='legacy' and status(pre,a)['route_epoch']==0
    assert snapshot(legacy.db_path.parent)==old


def test_activation_refuses_legacy_derived_documents(prepared,tmp_path):
    a,b,store,svc,owner,legacy,pre,ws,request=setup_activation(prepared,tmp_path)
    with closing(legacy._connect()) as con,con:
        con.execute('INSERT INTO rag_documents(workspace,path,language,route_id,content_hash) VALUES(?,?,?,?,?)',
                    (ws,'derived://synthetic','und','legacy','synthetic'))
    old=snapshot(legacy.db_path.parent)
    result=pre.commit_structural_rag_activation(str(a),request_id=request)
    assert not result['success'] and result['error_code']=='structural_derived_documents_unsupported',result
    assert status(pre,a)['active_profile']=='legacy' and snapshot(legacy.db_path.parent)==old



def test_local_operator_explicit_stage_status_activation_and_rollback(prepared,tmp_path):
    from types import SimpleNamespace
    from local_ai_hub.preprocess_rag_routes import structural_rag_request_status
    from local_ai_hub.rag_workspace_router import RAGWorkspaceRouter
    from local_ai_hub.service_review import ServiceReviewMixin
    a,b,store,svc,owner,legacy,_=prepared
    pre=make_registry(tmp_path/'registry.sqlite',svc,legacy)
    files={'a.py':b'def a(): pass'}
    ws=register(pre,a,files);wb=register(pre,b,{'b.py':b'def b(): pass'})
    seed_complete_legacy(legacy,a,ws,files);seed_complete_legacy(legacy,b,wb,{'b.py':b'def b(): pass'})
    router=RAGWorkspaceRouter(legacy);router.bind_registry(pre);pre.rag=router
    service=SimpleNamespace(config={'security':{'allowed_roots':[str(a)]}},preprocessor=pre)
    post=lambda payload,**kw:ServiceReviewMixin.preprocess(service,payload,**kw)
    def recorded(root,workspace):
        with closing(pre._connect()) as con:return structural_rag_request_status(pre,con,str(root),workspace)
    assert recorded(a,ws)=={'active_profile':'legacy','route_epoch':0,'recorded_status':'not_requested'}
    request={'action':'rag_route_stage','root':str(a),'backend':'openvino','device':'NPU.0'}
    assert post(request)['status_code']==403
    assert post({**request,'local_operator':True},local_operator=True)['status_code']==400
    assert post({**request,'root':str(b)},local_operator=True)['status_code']==403
    assert post({**request,'device':'AUTO'},local_operator=True)['status_code']==400
    assert status(pre,a) is None and status(pre,b) is None
    old=snapshot(legacy.db_path.parent);other=rows(store,b,'chunks')
    first=post(request,local_operator=True);assert first['success'] and first['status_code']==200,first
    rid=first['route_request_id'];assert recorded(a,ws)['readiness']=='pending'
    stage(pre,a,ws);stage(pre,a,ws)
    pending=status(pre,a)
    replay=post(request,local_operator=True)
    assert replay['route_request_id']==rid and replay['reused_request'] and status(pre,a)==pending
    assert router.store_for_workspace(ws) is legacy
    assert finish(pre,a,ws)['status']=='ready'
    ready=recorded(a,ws)
    assert ready['readiness']=='recorded_ready' and ready['source_revision_current'] and ready['target_files']==1
    assert post(request,local_operator=True)['route_request_id']==rid
    pre._dirty_paths_pending=lambda root:root==str(a)
    assert recorded(a,ws)['readiness']=='stale' and not recorded(a,ws)['source_revision_current']
    activate={'action':'rag_route_activate','root':str(a),'route_request_id':rid}
    assert not post(activate,local_operator=True)['success'] and router.store_for_workspace(ws) is legacy
    pre._dirty_paths_pending=lambda root:False
    assert post({**activate,'route_request_id':'0'*32},local_operator=True)['status_code']==409
    assert post({**activate,'route_request_id':'not-a-request'},local_operator=True)['status_code']==400
    result=post(activate,local_operator=True)
    assert result['success'] and result['route_epoch']==1 and router.store_for_workspace(ws) is pre._structural_rag_staging_store[1],result
    assert recorded(a,ws)['readiness']=='active' and recorded(a,ws)['route_epoch']==1
    assert router.store_for_workspace(wb) is legacy and recorded(b,wb)['recorded_status']=='not_requested'
    rollback=post({**activate,'action':'rag_route_rollback'},local_operator=True)
    assert rollback['success'] and rollback['route_epoch']==2 and router.store_for_workspace(ws) is legacy,rollback
    assert recorded(a,ws)['error_code']=='structural_route_rolled_back'
    assert snapshot(legacy.db_path.parent)==old and rows(store,b,'chunks')==other
