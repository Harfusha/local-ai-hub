from __future__ import annotations

from contextlib import closing
import hashlib
import pytest

from local_ai_hub.rag_workspace_router import RAGWorkspaceRouter
from test_managed_structural_index import prepared, rows, service
from test_preprocess_structural_rag_routes import setup_activation, make_registry, status
from test_rag_structural_store import snapshot


def bind(pre,legacy):
    router=RAGWorkspaceRouter(legacy)
    router.bind_registry(pre)
    pre.rag=router
    return router


def test_selected_route_existing_search_status_and_incremental_only(prepared,tmp_path):
    a,b,store,svc,owner,legacy,pre,ws,request=setup_activation(prepared,tmp_path)
    router=bind(pre,legacy);ws_b=router.workspace_id(str(b))
    other=rows(store,b,'chunks')
    default=router.search('b',workspace=ws_b,lexical_only=True,use_reranker=False)
    assert default['success'] and 'active_profile' not in default,default
    old=snapshot(legacy.db_path.parent)
    initial=router.revision(workspace=ws)
    assert pre.commit_structural_rag_activation(str(a),request_id=request)['success']
    assert router.store_for_workspace(ws) is pre._structural_rag_staging_store[1]
    result=router.search('a',workspace=ws,semantic_only=True,use_reranker=False)
    assert result['success'] and result['active_profile']=='structural_e5' and result['route_epoch']==1,result
    assert result['results'][0]['source_current_verified']
    assert router.revision(workspace=ws)==result['index_revision'] and router.revision(workspace=ws)!=initial
    assert router.store_for_workspace(ws_b) is legacy
    router.require_workspace_root(workspace=ws,root=a.as_posix())
    with pytest.raises(ValueError,match='root differs'):
        router.prune_missing(str(b),ws,[])
    stats=router.workspace_stats([ws,ws_b]);assert stats[ws]['active_profile']=='structural_e5' and stats[ws_b]['chunks']==1
    listed,total=router.list_workspaces(20,0)
    assert len({row['workspace'] for row in listed})==len(listed)==total
    assert next(row for row in listed if row['workspace']==ws)['active_profile']=='structural_e5'
    filtered,total_filtered=router.list_workspaces(20,0,ws_b)
    assert total_filtered==1 and filtered[0]['workspace']==ws_b
    calls=len(owner.calls)
    assert router.index(str(a),workspace=ws)['error_code']=='structural_full_index_use_project_refresh'
    assert router.ingest_document(root=str(a),workspace=ws,content='x',title='y')['error_code']=='structural_derived_ingest_unsupported'
    assert router.ingest_diagram(root=str(a),workspace=ws,image_path='anything')['error_code']=='structural_derived_ingest_unsupported'
    assert len(owner.calls)==calls
    (a/'a.py').write_bytes(b'def changed(): pass')
    updated=router.index_paths_step(str(a),workspace=ws,paths=['a.py'])
    assert updated['success'] and updated['processed_source_sha256']['a.py']==hashlib.sha256(b'def changed(): pass').hexdigest(),updated
    assert router.search('changed',workspace=ws,semantic_only=True,use_reranker=False)['results'][0]['text']=='def changed(): pass'
    assert snapshot(legacy.db_path.parent)==old and rows(store,b,'chunks')==other


def test_selected_route_restart_and_rollback_fences_search_result(prepared,tmp_path,monkeypatch):
    a,b,store,svc,owner,legacy,pre,ws,request=setup_activation(prepared,tmp_path)
    initial=bind(pre,legacy);assert pre.commit_structural_rag_activation(str(a),request_id=request)['success']
    reopened=make_registry(tmp_path/'registry.sqlite',svc,legacy);router=bind(reopened,legacy)
    assert router.route_profile(ws)=={'active_profile':'structural_e5','route_epoch':1}
    target=router.store_for_workspace(ws);search=target.search
    def raced(*args,**kwargs):
        value=search(*args,**kwargs)
        assert reopened.rollback_structural_rag_activation(str(a),request_id=request)['success']
        return value
    monkeypatch.setattr(target,'search',raced)
    result=router.search('a',workspace=ws,semantic_only=True,use_reranker=False)
    assert not result['success'] and result['error_code']=='rag_route_changed_during_search' and not result['results'],result
    assert router.store_for_workspace(ws) is legacy and router.route_profile(ws)=={'active_profile':'legacy','route_epoch':2}


def test_active_unavailable_never_creates_empty_or_falls_back(prepared,tmp_path,monkeypatch):
    a,b,store,svc,owner,legacy,pre,ws,request=setup_activation(prepared,tmp_path)
    router=bind(pre,legacy);assert pre.commit_structural_rag_activation(str(a),request_id=request)['success']
    import local_ai_hub.preprocess_rag_routes as routes
    absent=tmp_path/'absent'/'rag.sqlite3'
    monkeypatch.setattr(routes,'_target_database_path',lambda *args,**kw:absent)
    # Status reads the active structural metadata path without constructing the
    # search owner; model the same missing target through that passive reader.
    monkeypatch.setattr(routes,'read_structural_workspace_statuses',lambda *args,**kw:{})
    calls=[]
    monkeypatch.setattr(legacy,'search',lambda *args,**kw:calls.append(kw))
    result=router.search('a',workspace=ws,semantic_only=True,use_reranker=False)
    assert not result['success'] and result['error_code']=='structural_route_unavailable' and not result['results']
    assert not absent.exists() and not calls
    stats=router.workspace_stats([ws,router.workspace_id(str(b))])
    assert stats[ws]['route_status']=='unavailable' and stats[ws]['coverage_unknown']
    assert stats[router.workspace_id(str(b))]['chunks']==1


def test_named_docset_and_unrequested_legacy_unchanged(prepared,tmp_path):
    a,b,store,svc,owner,legacy,_=prepared
    pre=make_registry(tmp_path/'registry.sqlite',svc,legacy);router=bind(pre,legacy)
    assert router.store_for_workspace('docset:example') is legacy
    assert router.list_workspaces(3,0)==legacy.list_workspaces(3,0)
    with closing(pre._connect()) as con:
        assert con.execute("SELECT 1 FROM sqlite_master WHERE name='structural_rag_routes'").fetchone() is None


def test_legacy_fingerprint_reset_preserves_active_structural_registry(prepared,tmp_path):
    a,b,store,svc,owner,legacy,pre,ws,request=setup_activation(prepared,tmp_path)
    router=bind(pre,legacy);assert pre.commit_structural_rag_activation(str(a),request_id=request)['success']
    old=snapshot(legacy.db_path.parent);other=rows(store,b,'chunks')
    pre._rebalance_processing_slots=lambda con:None
    with closing(pre._connect()) as con,con:
        con.execute('ALTER TABLE projects ADD COLUMN retry_after REAL DEFAULT 0')
        con.execute('CREATE TABLE hot_query_state(root TEXT)')
        con.execute('CREATE TABLE task_capsules(root TEXT)')
        for table in ('hot_query_state','task_capsules'):
            con.executemany(f'INSERT INTO {table} VALUES(?)',[(str(a),),(str(b),)])
        active_before=con.execute('SELECT path,rag_hash FROM file_refs WHERE root=? ORDER BY path',(str(a),)).fetchall()
    pre._invalidate_rag_sync_state(legacy_only=True)
    with closing(pre._connect()) as con:
        assert con.execute('SELECT path,rag_hash FROM file_refs WHERE root=? ORDER BY path',(str(a),)).fetchall()==active_before
        assert con.execute('SELECT rag_hash FROM file_refs WHERE root=?',(str(b),)).fetchone()[0] is None
        for table in ('hot_query_state','task_capsules'):
            assert [row[0] for row in con.execute(f'SELECT root FROM {table}')]==[str(a)]
    assert router.route_profile(ws)=={'active_profile':'structural_e5','route_epoch':1}
    assert snapshot(legacy.db_path.parent)==old and rows(store,b,'chunks')==other
