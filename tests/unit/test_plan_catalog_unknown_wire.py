import sqlite3
from contextlib import closing
from types import SimpleNamespace

from local_ai_hub import registered_plan_catalog as catalog


def test_unavailable_catalog_keeps_plan_continuation_unknown(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    database = tmp_path / "registry.sqlite"
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, registered_at REAL)")
        con.execute("INSERT INTO projects VALUES (?,?)", (str(root.resolve()), 1.0))
        con.commit()

    def unavailable(*args, **kwargs):
        raise RuntimeError("synthetic unavailable workspace")

    monkeypatch.setattr(catalog, "RepoPlanWorkspace", unavailable)
    preprocessor = SimpleNamespace(_read_connection=lambda **kwargs: sqlite3.connect(database))
    status, page = catalog.build_plan_catalog({}, preprocessor)
    assert status == 200 and page["partial"] is True
    row = page["projects"][0]
    assert row["state"] == "unavailable"
    assert row["has_more_plans"] is None
    assert row["plans"] == [] and row["partial"] is True
    assert page["unavailable_count"] == 1
