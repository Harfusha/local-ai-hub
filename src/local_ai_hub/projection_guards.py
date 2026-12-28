"""Canonical SQLite definitions for projection snapshot invalidation."""
import hashlib
import sqlite3
from collections.abc import Iterator

ROW_KEYS = (
    ("task", "agent_tasks_projection", "task_id"),
    ("memory", "agent_memory_records", "record_id"),
    ("incident", "agent_incidents", "incident_id"),
)


def guard_definitions() -> Iterator[tuple[str, str, str, str]]:
    yield ("index", "idx_projection_record_identity", "agent_project_projection_records",
           "CREATE INDEX IF NOT EXISTS idx_projection_record_identity ON "
           "agent_project_projection_records(record_kind, record_id, repo_root)")
    for action, roots in (
        ("insert", "NEW.repo_root"), ("delete", "OLD.repo_root"),
        ("update", "OLD.repo_root, NEW.repo_root"),
    ):
        name = f"guard_projection_records_{action}"
        yield ("trigger", name, "agent_project_projection_records",
               f"""CREATE TRIGGER IF NOT EXISTS {name}
               AFTER {action.upper()} ON agent_project_projection_records BEGIN
               DELETE FROM agent_project_projection_snapshots WHERE repo_root IN ({roots});
               END""")
    for kind, table, column in ROW_KEYS:
        for action, event, condition in (
            ("delete", "DELETE", ""),
            ("update", f"UPDATE OF {column}", f"WHEN OLD.{column} IS NOT NEW.{column}"),
        ):
            name = f"guard_projection_{kind}_{action}"
            yield ("trigger", name, table, f"""CREATE TRIGGER IF NOT EXISTS {name}
                AFTER {event} ON {table} {condition} BEGIN
                DELETE FROM agent_project_projection_snapshots WHERE repo_root IN (
                    SELECT repo_root FROM agent_project_projection_records
                    WHERE record_kind='{kind}' AND record_id=OLD.{column}
                ); END""")


def expected_guard_hashes() -> dict[tuple[str, str, str], str]:
    return {
        (kind, name, table): hashlib.sha256(
            " ".join(sql.replace(" IF NOT EXISTS", "", 1).split()).casefold().encode("utf-8")
        ).hexdigest()
        for kind, name, table, sql in guard_definitions()
    }


_GUARD_HASHES = expected_guard_hashes()


def projection_guards_current(con: sqlite3.Connection) -> bool:
    expected = {(kind, name, table): digest for (kind, name, table), digest in _GUARD_HASHES.items()}
    names = [name for _, name, _ in expected]
    placeholders = ",".join("?" for _ in names)
    rows = con.execute(
        f"SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name IN ({placeholders})", names
    )
    found = {}
    for kind, name, table, sql in rows:
        normalized = " ".join((sql or "").split()).casefold()
        found[(kind, name, table)] = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return found == expected
