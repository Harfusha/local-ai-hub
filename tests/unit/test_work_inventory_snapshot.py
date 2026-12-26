import sqlite3
from contextlib import closing

from local_ai_hub.work_orchestrator import WorkOrchestrator


def test_work_inventory_count_and_rows_share_snapshot(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    database = tmp_path / "work.sqlite"
    with closing(sqlite3.connect(database)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("""CREATE TABLE work_orders(
            work_id TEXT PRIMARY KEY, root TEXT, state TEXT, created_at REAL,
            updated_at REAL, cancel_requested INTEGER, payload_json TEXT)""")
        writer.execute("INSERT INTO work_orders VALUES ('first',?,'queued',1,1,0,'{}')", (str(root),))
        writer.commit()

        class InterleavedReader:
            def __init__(self):
                self.connection = sqlite3.connect(database)
                self.connection.row_factory = sqlite3.Row

            def execute(self, sql, parameters=()):
                if sql.startswith("SELECT work_id"):
                    writer.execute("INSERT INTO work_orders VALUES ('second',?,'queued',2,2,0,'{}')", (str(root),))
                    writer.commit()
                return self.connection.execute(sql, parameters)

            def rollback(self):
                self.connection.rollback()

            def close(self):
                self.connection.close()

        work = object.__new__(WorkOrchestrator)
        work._connect = InterleavedReader
        result = work.inventory(str(root))
        assert result["total"] == 1
        assert [row["work_id"] for row in result["work_orders"]] == ["first"]
        assert writer.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0] == 2
