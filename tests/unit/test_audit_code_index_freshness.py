import hashlib
import sqlite3
from contextlib import closing

from tools import audit_code_index_freshness as audit_module


def test_sampled_freshness_distinguishes_changed_missing_and_outside(tmp_path, monkeypatch):
    roots = [tmp_path / name for name in ("fresh", "changed", "missing", "outside")]
    for root in roots:
        root.mkdir()
        (root / "a.py").write_bytes(b"answer = 42\n")
    digest = hashlib.sha256(b"answer = 42\n").hexdigest()
    (roots[1] / "a.py").write_bytes(b"answer = 43\n")
    (roots[2] / "a.py").unlink()
    projects, index = tmp_path / "projects.db", tmp_path / "index.db"
    with closing(sqlite3.connect(projects)) as con:
        con.execute("CREATE TABLE projects(root,status)")
        con.executemany("INSERT INTO projects VALUES(?, 'complete')", [(str(root),) for root in roots])
        con.commit()
    with closing(sqlite3.connect(index)) as con:
        con.execute("CREATE TABLE files(root,path,content_hash)")
        con.executemany("INSERT INTO files VALUES(?,?,?)", [
            (str(root), "../fresh/a.py" if root == roots[3] else "a.py", digest) for root in roots
        ])
        con.commit()
    monkeypatch.setattr(audit_module, "project_directory_available", lambda _: True)
    monkeypatch.setattr(audit_module, "_metadata_only_worktree_alias", lambda _: False)
    result = {row["sample"] for row in audit_module.audit(projects, index)}
    assert result == {"hash_matches", "hash_differs", "file_missing_or_unknown", "outside_root"}
