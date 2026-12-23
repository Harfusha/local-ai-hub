from contextlib import closing
import sqlite3

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.repo_tools import RepositoryTools


def test_schema_drops_unused_symbol_indexes_and_keeps_query_indexes(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    db_path = state_dir / "code-index.sqlite3"
    config = {
        "server": {"state_dir": str(state_dir)},
        "code_index": {"max_index_bytes": 64 * 1024 * 1024},
    }
    repo_tools = RepositoryTools(config)
    index = CodeIndex(config, repo_tools)
    index.close()
    with closing(sqlite3.connect(db_path)) as con:
        con.executescript("""
            CREATE INDEX idx_symbols_name_path ON symbols(root, name_path);
            CREATE INDEX idx_symbols_name_path_lc ON symbols(root, lower(name_path));
            CREATE INDEX idx_symbols_path ON symbols(root, path);
            CREATE INDEX idx_symbols_container ON symbols(root, container);
            """)
        con.executemany(
            "INSERT INTO symbols VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                (
                    "C:/work/project/with/long/root",
                    f"src/module_{number % 200}.py",
                    f"symbol_{number}",
                    "function",
                    number,
                    number + 1,
                    f"Namespace/Container{number % 100}",
                    f"Namespace/Container{number % 100}/symbol_{number}",
                    "def symbol(value: int) -> int",
                    "public",
                    "documentation for the indexed symbol",
                )
                for number in range(10_000)
            ),
        )
        con.commit()
        before_freelist = int(con.execute("PRAGMA freelist_count").fetchone()[0])
    index = CodeIndex(config, repo_tools)
    try:
        with closing(index._connect()) as con:
            names = {
                row[1]
                for row in con.execute("PRAGMA index_list(symbols)").fetchall()
            }
            path_lookup_plan = con.execute(
                "EXPLAIN QUERY PLAN SELECT * FROM symbols WHERE root=? AND path=?",
                ("C:/work/project/with/long/root", "src/module_1.py"),
            ).fetchall()
            name_path_lookup_plan = con.execute(
                "EXPLAIN QUERY PLAN SELECT path,name,kind,line,end_line,container,name_path "
                "FROM symbols WHERE root=? AND name_path=? ORDER BY path,line LIMIT ?",
                ("C:/work/project/with/long/root", "Namespace/Container1/symbol_1", 50),
            ).fetchall()
            after_freelist = int(con.execute("PRAGMA freelist_count").fetchone()[0])
        assert "idx_symbols_name_path" not in names
        assert "idx_symbols_name_path_lc" not in names
        assert "idx_symbols_container" not in names
        assert "idx_symbols_path" not in names
        assert "idx_symbols_name" in names
        assert "idx_symbols_name_lc" in names
        assert any("sqlite_autoindex_symbols_1" in str(row[3]) for row in path_lookup_plan)
        assert any("sqlite_autoindex_symbols_1" in str(row[3]) for row in name_path_lookup_plan)
        assert after_freelist > before_freelist
    finally:
        index.close()
