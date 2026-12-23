import sqlite3
import threading
from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor


def test_file_cards_resume_pending_chunker_migration(tmp_path):
    database = tmp_path / "preprocess.sqlite"

    def connect():
        return sqlite3.connect(database)

    with closing(connect()) as con:
        con.execute("CREATE TABLE file_refs(root,path,needs_hash)")
        con.execute("INSERT INTO file_refs VALUES('root','source.py',0)")
        con.commit()
    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock = threading.RLock()
    pre._connect = connect
    pre.rag = SimpleNamespace(chunker_migration_paths=lambda *args, **kwargs: ["source.py"])
    transitions = []
    pre._set_project = lambda root, **kwargs: transitions.append((root, kwargs))
    assert pre._step_file_card({"root": "root", "workspace": "workspace", "phase": "files"})
    assert transitions == [("root", {"phase": "rag"})]
