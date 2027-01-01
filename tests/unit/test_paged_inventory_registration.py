import sqlite3
import threading
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_inventory import _INVENTORY_PROCESS, _page_identity


@pytest.mark.parametrize("change", ["none", "replacement", "old_page", "old_owner", "old_request", "legacy"])
def test_paged_inventory_is_bound_to_registration_not_only_request(tmp_path, change):
    database = tmp_path / "inventory.sqlite3"
    root = str(tmp_path / "project")
    row = {"root": root, "workspace": "old-workspace", "registered_at": 100.0,
           "generation": 1, "phase": "inventory", "structural_hash": None,
           "inventory_completed_generation": 2}
    with closing(sqlite3.connect(database)) as con, con:
        con.executescript("""
            CREATE TABLE projects(root TEXT PRIMARY KEY,workspace TEXT,registered_at REAL,
                inventory_request_generation INTEGER,generation INTEGER,phase TEXT,status TEXT,
                paused INTEGER,force_refresh INTEGER,inventory_completed_generation INTEGER,
                inventory_hash TEXT,structural_hash TEXT,last_error TEXT,retry_after REAL,
                stats_json TEXT,updated_at REAL);
            CREATE TABLE inventory_page_state(root TEXT PRIMARY KEY,pass INTEGER,policy TEXT,size_gap INTEGER,
                request_generation INTEGER,owner TEXT);
            CREATE TABLE inventory_page_rows(root TEXT,path TEXT,size INTEGER,mtime_ns INTEGER,PRIMARY KEY(root,path));
            CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,size INTEGER,mtime_ns INTEGER,
                needs_hash INTEGER,rag_hash TEXT,generation INTEGER,card_key TEXT,updated_at REAL,
                PRIMARY KEY(root,path));
            CREATE TABLE source_index(root TEXT,path TEXT);
        """)
        con.execute("""INSERT INTO projects(root,workspace,registered_at,inventory_request_generation,
                    generation,phase,status,paused,force_refresh,inventory_completed_generation)
                    VALUES(?,?,100,3,1,'inventory','queued',0,0,2)""", (root, "old-workspace"))
        staged = dict(row, workspace="previous") if change == "old_page" else row
        key = "policy" if change == "legacy" else _page_identity(staged, "policy")
        con.execute("INSERT INTO inventory_page_state VALUES(?,3,?,0,?,?)",
                    (root, key, 2 if change == "old_request" else 3,
                     "former" if change == "old_owner" else _INVENTORY_PROCESS))
        con.execute("INSERT INTO inventory_page_rows VALUES(?,'module.py',1,1)", (root,))
        con.execute("INSERT INTO file_refs VALUES(?,'module.py','old-hash',1,1,0,'old-hash',1,NULL,0)", (root,))

    def connect():
        con = sqlite3.connect(database)
        con.row_factory = sqlite3.Row
        return con

    prep = ProjectPreprocessor.__new__(ProjectPreprocessor)
    prep.config = {}
    prep._dirty_lock = threading.RLock()
    prep._dirty_paths = {}
    prep._invalidate_status_cache = lambda: None

    def write(callback, **_kwargs):
        with closing(connect()) as con, con:
            return callback(con)

    prep._write_retry = write
    if change == "replacement":
        with closing(connect()) as con, con:
            con.execute("""UPDATE projects SET workspace='new-workspace',registered_at=200,
                        generation=8 WHERE root=?""", (root,))
            con.execute("""UPDATE file_refs SET content_hash='new-hash',rag_hash='new-hash',
                        size=99,mtime_ns=99,generation=8 WHERE root=?""", (root,))
    context = SimpleNamespace(config_digest="policy", config_is_current=lambda: True)
    published = prep._publish_paged_inventory(row, SimpleNamespace(), context, 3, False, True)
    with closing(connect()) as con:
        project = con.execute("SELECT workspace,generation,phase,inventory_request_generation FROM projects").fetchone()
        ref = con.execute("SELECT content_hash,rag_hash,size,mtime_ns,needs_hash,generation FROM file_refs").fetchone()
        pages = con.execute("SELECT COUNT(*) FROM inventory_page_state").fetchone()[0]
    if change in {"old_page", "old_request", "old_owner", "legacy"}:
        assert published is False
        assert tuple(project) == ("old-workspace", 1, "inventory", 3)
        assert tuple(ref) == ("old-hash", "old-hash", 1, 1, 0, 1)
        assert pages == 1
    elif change == "replacement":
        assert published is False
        assert tuple(project) == ("new-workspace", 8, "inventory", 3)
        assert tuple(ref) == ("new-hash", "new-hash", 99, 99, 0, 8)
        assert pages == 1
    else:
        assert published is True
        assert tuple(project) == ("old-workspace", 2, "hash", 3)
        assert tuple(ref) == ("old-hash", "old-hash", 1, 1, 1, 2)
        assert pages == 0
