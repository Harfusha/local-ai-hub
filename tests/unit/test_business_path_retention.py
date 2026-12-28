"""Derived business page deletion follows exact admitted source removal."""
from contextlib import closing
import sqlite3
import threading

import pytest
from local_ai_hub.business_search_revision import ensure_business_search_revisions
from local_ai_hub.preprocess import ProjectPreprocessor, initialize_fts_rows, insert_fts_rows
from local_ai_hub.preprocess_storage import _business_search_revision


@pytest.fixture
def indexed(tmp_path):
    root=tmp_path/"repo"
    root.mkdir()
    other=tmp_path/"separate"
    other.mkdir()
    (root/"reappeared.py").write_text("new content\n",encoding="utf-8")
    (root/"present.py").write_text("current content\n",encoding="utf-8")
    db=tmp_path/"pre.sqlite"
    def connect():
        con=sqlite3.connect(db)
        con.row_factory=sqlite3.Row
        return con
    with closing(connect()) as con:
        con.executescript("""
            CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,needs_hash INTEGER,rag_hash TEXT,card_key TEXT,
                PRIMARY KEY(root,path));
            CREATE TABLE source_index(root TEXT,path TEXT,PRIMARY KEY(root,path));
            CREATE TABLE content_cards(card_key TEXT PRIMARY KEY,card_json TEXT,model TEXT);
            CREATE TABLE project_business_logic_pages(root TEXT,path TEXT,input_digest TEXT,draft_json TEXT,updated_at REAL,
                PRIMARY KEY(root,path,input_digest));
            CREATE TABLE project_business_logic_terms(root TEXT,term TEXT,path TEXT,input_digest TEXT,
                PRIMARY KEY(root,term,path,input_digest));
            CREATE INDEX idx_business_logic_terms_path ON project_business_logic_terms(root,path);
            CREATE TABLE module_cards(root TEXT);
            CREATE TABLE project_cards(root TEXT);
            CREATE TABLE hot_query_state(root TEXT);
            CREATE TABLE task_capsules(root TEXT);
        """)
        initialize_fts_rows(con,allow_create=True)
        ensure_business_search_revisions(con,allow_create=True)
        rows=[(str(root),"deleted.py","old"),(str(root),"changed.py","new"),
              (str(root),"reappeared.py","old"),(str(root),"present.py","old"),
              (str(root),"uncertain.py","old"),(str(other),"deleted.py","other")]
        con.executemany("INSERT INTO file_refs VALUES(?,?,?,0,'rag',NULL)",rows)
        con.executemany("INSERT INTO source_index VALUES(?,?)",[(r,p) for r,p,_ in rows])
        insert_fts_rows(con,[(r,p,"synthetic indexed source") for r,p,_ in rows])
        for r,p,d in rows+[(str(root),"unrelated_orphan.py","unrelated")]:
            for version in ("current","historical") if p=="deleted.py" else ("current",):
                digest=f"{d}-{version}"
                con.execute("INSERT INTO project_business_logic_pages VALUES(?,?,?,'{}',0)",(r,p,digest))
                con.executemany("INSERT INTO project_business_logic_terms VALUES(?,?,?,?)",
                                [(r,"rule",p,digest),(r,"order",p,digest)])
        con.commit()
    pre=ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock,pre._stats_lock=threading.RLock(),threading.RLock()
    pre._connect,pre._stats=connect,{}
    pre.code_index=pre.deterministic=None
    def write(callback):
        with closing(connect()) as con,con:
            return callback(con)
    pre._write_retry=write
    return pre,connect,str(root),str(other)


def _derived(con,root):
    return ({tuple(row) for row in con.execute("SELECT path,input_digest FROM project_business_logic_pages WHERE root=?",(root,))},
            {tuple(row) for row in con.execute("SELECT path,input_digest,term FROM project_business_logic_terms WHERE root=?",(root,))})


def test_exact_missing_reference_removal_prunes_only_admitted_business_path(indexed):
    pre,connect,root,other=indexed
    with closing(connect()) as con:
        before=_derived(con,root)
        other_before=_derived(con,other)
        revision=_business_search_revision(con,root,{"order"})
        other_revision=_business_search_revision(con,other,{"order"})
    pre._reconcile_missing_reference_rows(root=root,
        missing=["deleted.py","changed.py","reappeared.py","uncertain.py"],
        existence={"deleted.py":"missing","changed.py":"missing","reappeared.py":"missing","uncertain.py":"unavailable"},
        pending_hashes={p:"old" for p in ("deleted.py","changed.py","reappeared.py","uncertain.py")})
    with closing(connect()) as con:
        after=_derived(con,root)
        assert after==tuple({r for r in group if r[0]!="deleted.py"} for group in before)
        assert _derived(con,other)==other_before
        assert _business_search_revision(con,root,{"order"})!=revision
        assert _business_search_revision(con,other,{"order"})==other_revision
        refs={str(row[0]):(str(row[1]),row[2]) for row in con.execute(
            "SELECT path,content_hash,needs_hash FROM file_refs WHERE root=?",(root,))}
        assert "deleted.py" not in refs and refs["changed.py"]==("new",0)
        assert refs["reappeared.py"]==("old",1) and refs["uncertain.py"]==("old",1)


def test_periodic_missing_file_prune_removes_derived_pages_without_synthesis(indexed):
    pre,connect,root,other=indexed
    with closing(connect()) as con:
        before=_derived(con,root)
        other_before=_derived(con,other)
    assert pre._prune_missing_file_refs(root)==3
    with closing(connect()) as con:
        assert _derived(con,root)==tuple({r for r in group if r[0] not in {"deleted.py","changed.py","uncertain.py"}} for group in before)
        assert _derived(con,other)==other_before
        assert {row[0] for row in con.execute("SELECT path FROM file_refs WHERE root=?",(root,))}=={"present.py","reappeared.py"}


def test_business_cleanup_failure_rolls_back_exact_file_ref_removal(indexed):
    pre,connect,root,_=indexed
    with closing(connect()) as con,con:
        before=_derived(con,root)
        revision=_business_search_revision(con,root,{"order"})
        con.execute("CREATE TRIGGER reject_business_cleanup BEFORE DELETE ON project_business_logic_terms "
                    "BEGIN SELECT RAISE(ABORT,'synthetic business cleanup failure'); END")
    with pytest.raises(sqlite3.IntegrityError,match="synthetic business cleanup"):
        pre._reconcile_missing_reference_rows(root=root,missing=["deleted.py"],
            existence={"deleted.py":"missing"},pending_hashes={"deleted.py":"old"})
    with closing(connect()) as con:
        assert _derived(con,root)==before
        assert _business_search_revision(con,root,{"order"})==revision
        assert con.execute("SELECT 1 FROM file_refs WHERE root=? AND path='deleted.py'",(root,)).fetchone()
        assert con.execute("SELECT 1 FROM source_index WHERE root=? AND path='deleted.py'",(root,)).fetchone()
        assert con.execute("SELECT 1 FROM source_fts_bindings WHERE root=? AND path='deleted.py'",(root,)).fetchone()


def test_scoped_cleanup_refuses_any_still_referenced_path(indexed):
    from local_ai_hub.business_search_revision import delete_removed_business_paths

    _,connect,root,other=indexed
    with closing(connect()) as con,con:
        before=_derived(con,root)
        other_before=_derived(con,other)
        revision=_business_search_revision(con,root,{"order"})
        delete_removed_business_paths(con,root,["present.py","present.py","changed.py"])
        assert _derived(con,root)==before and _derived(con,other)==other_before
        assert _business_search_revision(con,root,{"order"})==revision


@pytest.mark.parametrize("mode",["watcher","full"])
def test_inventory_removes_business_cache_in_same_admitted_path_transaction(tmp_path,mode):
    from unittest.mock import MagicMock
    from local_ai_hub.repo_tools import RepositoryTools

    root=tmp_path/"repo"
    root.mkdir()
    target=root/"deleted.py"
    target.write_text("value = 1\n",encoding="utf-8")
    survivor=root/"present.py"
    survivor.write_text("value = 2\n",encoding="utf-8")
    key=str(root.resolve())
    config={"server":{"state_dir":str(tmp_path/"state")},"preprocessing":{"enabled":False,"fs_watcher_enabled":False}}
    repo=RepositoryTools(config)
    rag=MagicMock()
    rag.workspace_id.return_value="workspace"
    pre=ProjectPreprocessor(config,services=MagicMock(),rag=rag,scheduler=MagicMock(),runtime=MagicMock(),repo_tools=repo)
    try:
        pre.enabled=True
        pre.register(key)
        pre._yield=lambda:False
        with closing(pre._connect()) as con:
            row=dict(con.execute("SELECT * FROM projects WHERE root=?",(key,)).fetchone())
        assert pre._step_inventory(row)
        with closing(pre._connect()) as con,con:
            refs={row[0] for row in con.execute("SELECT path FROM file_refs WHERE root=?",(key,))}
            assert {target.name,survivor.name} <= refs
            for name in (target.name,survivor.name):
                con.execute("INSERT INTO project_business_logic_pages VALUES(?,?,?,'{}',0)",(key,name,"digest"))
                con.execute("INSERT INTO project_business_logic_terms VALUES(?,?,?,?)",(key,"order",name,"digest"))
            before=_derived(con,key)
            row=dict(con.execute("SELECT * FROM projects WHERE root=?",(key,)).fetchone())
        target.unlink()  # only this disposable synthetic source
        if mode=="watcher":
            assert pre._step_incremental_inventory(row,{target.name})
        else:
            assert pre._step_inventory(row)
        with closing(pre._connect()) as con:
            assert _derived(con,key)==tuple({r for r in group if r[0]!=target.name} for group in before)
            refs={row[0] for row in con.execute("SELECT path FROM file_refs WHERE root=?",(key,))}
            assert target.name not in refs and survivor.name in refs
    finally:
        pre.close()
