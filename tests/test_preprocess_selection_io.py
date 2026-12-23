import sqlite3

from local_ai_hub.preprocess_scheduler import PreprocessSchedulerMixin
from local_ai_hub.sqlite_support import quick_check_io_error
from local_ai_hub import sqlite_support


def test_selection_retries_only_sqlite_io_errors():
    io_error = sqlite3.OperationalError("disk I/O error")
    io_error.sqlite_errorcode = sqlite3.SQLITE_IOERR
    assert PreprocessSchedulerMixin._is_selection_io_error(io_error)
    assert not PreprocessSchedulerMixin._is_selection_io_error(sqlite3.OperationalError("bad query"))
    assert not PreprocessSchedulerMixin._is_selection_io_error(OSError("disk I/O error"))


def test_quick_check_distinguishes_io_failure_from_corruption():
    assert quick_check_io_error("Tree 30 page 200023: unable to get the page. error code=266")
    assert not quick_check_io_error("row 3 missing from index idx")
    assert not quick_check_io_error("error code=11")


def test_maintenance_interrupts_expensive_sql(tmp_path, monkeypatch):
    path = tmp_path / "maintenance.sqlite3"
    sqlite3.connect(path).close()

    class SlowCheckConnection(sqlite3.Connection):
        def execute(self, sql, *args):
            if sql == "PRAGMA quick_check(1)":
                return super().execute(
                    "WITH RECURSIVE n(x) AS (VALUES(0) UNION ALL SELECT x+1 FROM n WHERE x<100000000) "
                    "SELECT sum(x) FROM n"
                )
            return super().execute(sql, *args)

    monkeypatch.setattr(sqlite_support, "connect_sqlite",
                        lambda *args, **kwargs: sqlite3.connect(path, factory=SlowCheckConnection))
    result = sqlite_support.optimize_db(path, timeout_seconds=0.1)
    assert result["timed_out"] is True
    assert result["error"] == "sqlite_maintenance_timeout"
