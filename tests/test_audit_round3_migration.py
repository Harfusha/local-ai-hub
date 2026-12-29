import json
import sqlite3
from contextlib import closing

import pytest

from tools.embedding_reset import restore_embedding_reset_backup


def _database(path, value):
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE example (value TEXT)")
        connection.execute("INSERT INTO example VALUES (?)", (value,))
        connection.commit()


def _value(path):
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute("SELECT value FROM example").fetchone()[0]


@pytest.mark.parametrize("damage", ["missing", "corrupt"])
def test_embedding_restore_preflights_all_databases(tmp_path, damage):
    state = tmp_path / "state"
    state.mkdir()
    backup = tmp_path / "state.embedding-reset-v8.0-123"
    backup.mkdir()
    names = ["rag.sqlite3", "cache.sqlite3"]
    (backup / "manifest.json").write_text(
        json.dumps({"format": 1, "migration": "8.0", "databases": names}),
        encoding="utf-8",
    )
    for name in names:
        _database(state / name, "live")
    _database(backup / names[0], "old")
    if damage == "corrupt":
        (backup / names[1]).write_bytes(b"not a SQLite database")

    with pytest.raises((RuntimeError, sqlite3.DatabaseError)):
        restore_embedding_reset_backup(state, backup)

    assert [_value(state / name) for name in names] == ["live", "live"]
