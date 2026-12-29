from contextlib import closing,contextmanager
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub import preprocess


@contextmanager
def _fixture(tmp_path,*,count=1000):
    root=tmp_path/'repo';root.mkdir();other=tmp_path/'other';other.mkdir();state=tmp_path/'state'
    config={'server':{'state_dir':str(state)},'preprocessing':{'enabled':False,'deterministic_files_per_step':8}}
    repo=RepositoryTools(config);engine=DeterministicEngine(config,repo);rag=MagicMock();rag.workspace_id.return_value='fixture-workspace'
    prep=ProjectPreprocessor(config,services=MagicMock(),rag=rag,scheduler=MagicMock(),runtime=MagicMock(),repo_tools=repo,deterministic=engine)
    prep.enabled=True;prep._yield=lambda:False
    try:
        assert prep.register(str(root))['success'];prep._set_project(str(root),phase='deterministic')
        rows=[(str(root),f'f{i:06d}.py',f'h{i}',100,0,0,0,1.0) for i in range(count)]
        rows.extend([(str(root),'A.py','alpha',10,0,0,0,1.0),(str(root),'ž.py','z',10,0,0,0,1.0),
                     (str(root),'empty.py','',10,0,0,0,1.0),(str(root),'pending-hash.py','other',10,0,1,0,1.0),
                     (str(other),'foreign.py','foreign',10,0,0,0,1.0)])
        with closing(prep._connect()) as con,con:con.executemany('INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,generation,updated_at) VALUES(?,?,?,?,?,?,?,?)',rows)
        det_rows=[(str(root),f'f{i:06d}.py',f'h{i}','python',0) for i in range(count) if i%2==0]
        det_rows.extend([(str(root),'orphan.py','orphan','python',0),(str(other),'f000001.py','h1','python',0)])
        with closing(engine._connect()) as con,con:con.executemany('INSERT INTO files(root,path,content_hash,language,updated_at) VALUES(?,?,?,?,?)',det_rows)
        prep._prune_missing_file_refs=lambda _root:None # fixture only measures existing SQL selection, not physical files
        yield root,other,prep,engine
    finally:prep.close();engine.close()


def _expected(prep,engine,root,limit):
    with closing(prep._connect()) as con:
        refs=[tuple(r) for r in con.execute("SELECT path,content_hash FROM file_refs WHERE root=? AND needs_hash=0 AND content_hash<>'' ORDER BY path",(str(root),))]
    with closing(engine._connect()) as con:existing=dict(con.execute('SELECT path,content_hash FROM files WHERE root=?',(str(root),)))
    return [(p,h) for p,h in refs if existing.get(p)!=h][:limit],refs


def _row(prep,root):return dict(prep._project_row(str(root)))


def test_actual_phase_uses_readonly_join_and_keeps_exact_order_prune_once(tmp_path,monkeypatch):
    with _fixture(tmp_path) as (root,other,prep,engine):
        expected,refs=_expected(prep,engine,root,8);pruned=[];selected=[];opens=[];queries=[]
        monkeypatch.setattr(engine,'prune',lambda r,paths:pruned.append((r,list(paths))))
        monkeypatch.setattr(engine,'update_files_batch',lambda r,items:(selected.append(list(items)),{'success':True,'updated':len(items),'cached':0,'failed':0})[1])
        real=preprocess.connect_sqlite
        def connect(path,*a,**kwargs):
            opens.append((Path(path).name,kwargs.get('read_only',False)));con=real(path,*a,**kwargs);con.set_trace_callback(queries.append);return con
        monkeypatch.setattr(preprocess,'connect_sqlite',connect)
        assert prep._step_deterministic(_row(prep,root));assert selected==[expected]
        assert pruned==[(str(root),[p for p,h in refs])]
        next_row=_row(prep,root);opens.clear();queries.clear()
        assert prep._step_deterministic(next_row);assert selected[-1]==expected and len(pruned)==1
        assert opens==[('preprocess.sqlite3',True)]
        assert any('ATTACH DATABASE' in q and 'mode=ro' in q for q in queries)
        assert any('LEFT JOIN det.files' in q and 'LIMIT 8' in q for q in queries)
        assert not any('SELECT path,content_hash FROM file_refs' in q for q in queries)


def test_exact_join_reobserves_ref_and_index_mutations_no_stale_cursor(tmp_path):
    with _fixture(tmp_path) as (root,other,prep,engine):
        expected,_=_expected(prep,engine,root,8)
        assert prep._deterministic_pending_readonly(str(root),8)==expected
        with closing(engine._connect()) as con,con:
            con.execute('INSERT INTO files(root,path,content_hash,language,updated_at) VALUES(?,?,?,?,0)',(str(root),'A.py','alpha','python'))
            con.execute("DELETE FROM files WHERE root=? AND path='f000000.py'",(str(root),))
        with closing(prep._connect()) as con,con:
            con.execute("UPDATE file_refs SET content_hash='changed' WHERE root=? AND path='f000002.py'",(str(root),))
            con.execute("UPDATE file_refs SET needs_hash=1 WHERE root=? AND path='f000003.py'",(str(root),))
        current,_=_expected(prep,engine,root,8)
        assert current!=expected and prep._deterministic_pending_readonly(str(root),8)==current
        assert all(path not in ('foreign.py','empty.py','pending-hash.py','f000003.py') for path,_ in current)


def test_readonly_join_rejects_noncanonical_owner_path_without_open(tmp_path,monkeypatch):
    with _fixture(tmp_path) as (root,other,prep,engine):
        original=engine.db_path;foreign=tmp_path/'foreign.sqlite3';foreign.write_bytes(b'not a database')
        engine.db_path=foreign;calls=[]
        connect=preprocess.connect_sqlite
        monkeypatch.setattr(preprocess,'connect_sqlite',lambda *a,**k:(calls.append(a[0]),connect(*a,**k))[1])
        assert prep._deterministic_pending_readonly(str(root),8) is None and calls==[]
        engine.db_path=original


def test_readonly_join_rejects_replaced_identity_and_does_not_create_missing_db(tmp_path,monkeypatch):
    with _fixture(tmp_path) as (root,other,prep,engine):
        original=engine.db_path;backup=original.with_name('temporary-owned-db.sqlite3')
        original.rename(backup)
        try:assert prep._deterministic_pending_readonly(str(root),8) is None and not original.exists()
        finally:backup.rename(original)


def test_supported_owner_attaches_readonly_both_database_writes_rejected(tmp_path,monkeypatch):
    with _fixture(tmp_path) as (root,other,prep,engine):
        original=preprocess.connect_sqlite;checked=[]
        class Probe:
            def __init__(self,con):self.con=con
            def execute(self,sql,params=()):
                result=self.con.execute(sql,params)
                if 'ATTACH DATABASE' in sql:
                    import sqlite3
                    for table in ('main.file_refs','det.files'):
                        with pytest.raises(sqlite3.OperationalError,match='readonly'):
                            self.con.execute('DELETE FROM '+table+' WHERE 1=0')
                        checked.append(table)
                return result
            def __getattr__(self,name):return getattr(self.con,name)
        monkeypatch.setattr(preprocess,'connect_sqlite',lambda *a,**k:Probe(original(*a,**k)))
        expected,_=_expected(prep,engine,root,8)
        assert prep._deterministic_pending_readonly(str(root),8)==expected
        assert checked==['main.file_refs','det.files']


def test_join_failure_preserves_existing_exact_fallback_selection(tmp_path,monkeypatch):
    with _fixture(tmp_path) as (root,other,prep,engine):
        expected,_=_expected(prep,engine,root,8);selected=[]
        monkeypatch.setattr(engine,'prune',lambda *_:None)
        monkeypatch.setattr(engine,'update_files_batch',lambda r,items:(selected.append(list(items)),{'updated':len(items),'cached':0,'failed':0})[1])
        real=preprocess.connect_sqlite
        def connect(path,*args,**kwargs):
            if kwargs.get('read_only'):
                import sqlite3
                raise sqlite3.OperationalError('synthetic unavailable readonly join')
            return real(path,*args,**kwargs)
        monkeypatch.setattr(preprocess,'connect_sqlite',connect)
        assert prep._step_deterministic(_row(prep,root)) and selected==[expected]


def test_readonly_join_discards_results_if_database_identity_changes_after_query(tmp_path,monkeypatch):
    with _fixture(tmp_path) as (root,other,prep,engine):
        target=engine.db_path;backup=target.with_name('owned-prior.sqlite3');original=preprocess.connect_sqlite;changed=[]
        class Cursor:
            def __init__(self,cursor):self.cursor=cursor
            def fetchall(self):
                rows = self.cursor.fetchall()
                changed.append("fetched")
                return rows
        class Probe:
            def __init__(self,con):self.con=con
            def close(self):
                # Windows holds the attached file until SQLite closes the connection.
                self.con.close()
                if changed:
                    target.rename(backup)
                    target.write_bytes(b'synthetic replacement')
                    changed.append("replaced")
            def execute(self,sql,params=()):
                result=self.con.execute(sql,params)
                return Cursor(result) if 'LEFT JOIN det.files' in sql else result
            def __getattr__(self,name):return getattr(self.con,name)
        monkeypatch.setattr(preprocess,'connect_sqlite',lambda *a,**k:Probe(original(*a,**k)))
        try:assert prep._deterministic_pending_readonly(str(root),8) is None and changed == ["fetched", "replaced"]
        finally:
            if backup.exists():target.unlink();backup.rename(target)


def test_readonly_join_rejects_redirecting_database_path(tmp_path,monkeypatch):
    with _fixture(tmp_path) as (root,other,prep,engine):
        target=engine.db_path;backup=target.with_name('owned-prior.sqlite3');target.rename(backup)
        try:
            try:
                target.symlink_to(backup)
            except OSError as exc:
                if getattr(exc, "winerror", None) == 1314:
                    pytest.skip("Windows symlink privilege unavailable")
                raise
            monkeypatch.setattr(preprocess,'connect_sqlite',lambda *a,**k:pytest.fail('redirecting optimization path must not open'))
            assert prep._deterministic_pending_readonly(str(root),8) is None
        finally:
            if target.is_symlink():
                target.unlink()
            backup.rename(target)


def test_confirmed_empty_join_advances_without_fallback_or_fake_pending(tmp_path,monkeypatch):
    with _fixture(tmp_path,count=16) as (root,other,prep,engine):
        _,refs=_expected(prep,engine,root,100)
        with closing(engine._connect()) as con,con:
            con.executemany('INSERT OR REPLACE INTO files(root,path,content_hash,language,updated_at) VALUES(?,?,?,?,0)',[(str(root),p,h,'python') for p,h in refs])
        row=_row(prep,root);key=(str(root),row['generation'],row['inventory_completed_generation'])
        prep._deterministic_pruned_generations.add(key);prep._missing_refs_checked_generations.add(key)
        monkeypatch.setattr(engine,'update_files_batch',lambda *a,**k:pytest.fail('confirmed empty has no pending updates'))
        monkeypatch.setattr(engine,'prune',lambda *a,**k:pytest.fail('already pruned generation'))
        calls=[]
        for name in ('refresh_manifests','precompute_test_mappings','find_hotspots','get_centrality_ranks','precompute_dead_code'):
            monkeypatch.setattr(engine,name,lambda *a,n=name,**k:calls.append(n) or {})
        monkeypatch.setattr(prep,'_connect',lambda *a,**k:pytest.fail('readonly empty should not fallback to full ref scan'))
        transitions=[];monkeypatch.setattr(prep,'_set_project',lambda r,**kw:transitions.append((r,kw)))
        assert prep._step_deterministic(row) and transitions==[(str(root),{'phase':'lexical'})]
        assert calls==['refresh_manifests','precompute_test_mappings','find_hotspots','get_centrality_ranks','precompute_dead_code']
