"""Transactional revision tracking for business-search cursors."""

import json
import re
import sqlite3
from collections.abc import Iterable, Mapping

from .sqlite_support import sqlite_batches


def delete_removed_business_paths(con: sqlite3.Connection, root: str, paths: Iterable[str]) -> None:
    """Prune only caller-admitted removed paths with no current file reference.

    Call within the existing file-reference writer transaction. The canonical
    root/path indexes scope cleanup to the affected derived pages and terms.
    """
    for batch in sqlite_batches(sorted(set(paths))):
        placeholders = ",".join("?" for _ in batch)
        for table in ("project_business_logic_pages", "project_business_logic_terms"):
            con.execute(
                f"DELETE FROM {table} WHERE root=? AND path IN ({placeholders}) AND NOT EXISTS ("
                f"SELECT 1 FROM file_refs WHERE file_refs.root={table}.root AND file_refs.path={table}.path)",
                (root, *batch),
            )

def delete_superseded_business_pages(
    con: sqlite3.Connection, root: str, changed_hashes: Mapping[str, str],
) -> None:
    """Retire only canonical derived pages superseded by an admitted ref digest.

    Keep current, unproven, and mixed-source entries. This is a bounded writer
    operation on changed paths, never a project-wide cache scan.
    """
    if not changed_hashes:
        return
    from .preprocess_cards import _business_logic_page_digest

    def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("ambiguous derived page")
        return result

    def reject_constant(value: str) -> object:
        raise ValueError(f"non-finite derived page field: {value}")

    for batch in sqlite_batches(sorted(changed_hashes)):
        placeholders = ",".join("?" for _ in batch)
        rows = con.execute(
            f"""SELECT p.path,p.input_digest,p.draft_json,f.content_hash
                  FROM project_business_logic_pages p JOIN file_refs f
                    ON f.root=p.root AND f.path=p.path
                 WHERE p.root=? AND p.path IN ({placeholders})""",
            (root, *batch),
        )
        obsolete = []
        for path, digest, raw, current in rows:
            if (current != changed_hashes[path] or not isinstance(current, str)
                    or not re.fullmatch(r"[a-f0-9]{64}", current)):
                continue
            try:
                draft = json.loads(raw, object_pairs_hook=unique_object, parse_constant=reject_constant)
                evidence = draft.get("evidence") if isinstance(draft, dict) else None
                if (not isinstance(evidence, list) or not 1 <= len(evidence) <= 64
                        or draft.get("epistemic_class") != "llm_draft"):
                    continue
                sources = [item["source"] for item in evidence
                           if isinstance(item, dict) and isinstance(item.get("source"), dict)]
                if len(sources) != len(evidence):
                    continue
                if not all(source.get("path") == path
                           and isinstance(source.get("content_digest"), str)
                           and re.fullmatch(r"[a-f0-9]{64}", source["content_digest"])
                           for source in sources):
                    continue
                source_digests = {source["content_digest"] for source in sources}
                if len(source_digests) != 1 or current in source_digests:
                    continue
                if _business_logic_page_digest(draft) != digest:
                    continue
            except (TypeError, ValueError, RecursionError):
                continue
            obsolete.append((root, path, digest))
        if obsolete:
            for table in ("project_business_logic_terms", "project_business_logic_pages"):
                con.executemany(f"DELETE FROM {table} WHERE root=? AND path=? AND input_digest=?", obsolete)


def business_search_revisions_valid(con: sqlite3.Connection) -> bool:
    tables = {str(row[0]) for row in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
        "('business_search_identity','business_search_revisions')"
    )}
    if len(tables) != 2:
        return False
    identity = con.execute("SELECT epoch FROM business_search_identity WHERE singleton=1").fetchone()
    if not identity or not isinstance(identity[0], str) or len(identity[0]) != 32:
        return False
    if set(identity[0]) - set("0123456789abcdef"):
        return False
    index_columns = [str(row[2]) for row in con.execute("PRAGMA index_info(idx_file_refs_card_root)")]
    if index_columns != ["card_key", "root"]:
        return False
    def normalized(sql: str) -> str:
        return " ".join(sql.replace("IF NOT EXISTS ", "").strip().rstrip(";").split())
    actual = {str(row[0]): normalized(str(row[1])) for row in con.execute(
        "SELECT name,sql FROM sqlite_master WHERE type='trigger' AND name GLOB 'business_search_*'"
    )}
    for sql in _business_search_triggers():
        name = sql.split()[5]
        if actual.get(name) != normalized(sql):
            return False
    return True


def ensure_business_search_revisions(con: sqlite3.Connection, *, allow_create: bool = False) -> None:
    if business_search_revisions_valid(con):
        return
    if not allow_create:
        raise RuntimeError("preprocessing update migration required: missing business search revisions")
    # Keep revisions after a root is removed to prevent cursor reuse on re-registration.
    statements = ["""
        CREATE TABLE IF NOT EXISTS business_search_identity (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), epoch TEXT NOT NULL
        );
        INSERT OR IGNORE INTO business_search_identity VALUES(1, lower(hex(randomblob(16))));
        CREATE TABLE IF NOT EXISTS business_search_revisions (
            root TEXT PRIMARY KEY, revision INTEGER NOT NULL
        );
        INSERT OR IGNORE INTO business_search_revisions(root, revision)
            SELECT root, 0 FROM project_business_logic_pages GROUP BY root;
        CREATE INDEX IF NOT EXISTS idx_file_refs_card_root ON file_refs(card_key, root);
    """]

    statements.extend(_business_search_triggers())
    con.executescript("BEGIN IMMEDIATE;\n" + "\n".join(statements) + "\nCOMMIT;")
    if not business_search_revisions_valid(con):
        raise RuntimeError("business search revision schema failed verification")


def _business_search_triggers() -> list[str]:
    statements: list[str] = []

    def bump(root_expression: str) -> str:
        return (f"INSERT INTO business_search_revisions(root, revision) VALUES({root_expression}, 1) "
                "ON CONFLICT(root) DO UPDATE SET revision=revision+1;")

    for table, columns in (
        ("project_business_logic_pages", ("root", "path", "input_digest", "draft_json")),
        ("project_business_logic_terms", ("root", "term", "path", "input_digest")),
        ("file_refs", ("root", "path", "content_hash", "card_key")),
    ):
        for event, body in (("INSERT", bump("NEW.root")), ("DELETE", bump("OLD.root")),
                            ("UPDATE", bump("OLD.root") + bump("NEW.root"))):
            condition = ""
            if event == "UPDATE":
                condition = " WHEN " + " OR ".join(f"OLD.{col} IS NOT NEW.{col}" for col in columns)
            # Unindexed roots have no search results to invalidate.
            if table == "file_refs":
                guard = "EXISTS(SELECT 1 FROM business_search_revisions WHERE root="
                root = "OLD.root" if event == "DELETE" else "NEW.root"
                check = guard + root + ")"
                if event == "UPDATE":
                    check = "(" + check + " OR " + guard + "OLD.root))"
                condition += (" AND " if condition else " WHEN ") + check
            statements.append(f"CREATE TRIGGER IF NOT EXISTS business_search_{table}_{event.lower()} "
                              f"AFTER {event} ON {table}{condition} BEGIN {body} END;")

    for event, keys in (("INSERT", "NEW.card_key"), ("DELETE", "OLD.card_key"),
                        ("UPDATE", "OLD.card_key, NEW.card_key")):
        condition = ""
        if event == "UPDATE":
            condition = " WHEN " + " OR ".join(
                f"OLD.{col} IS NOT NEW.{col}" for col in ("card_key", "card_json", "model")
            )
        statements.append(f"""
            CREATE TRIGGER IF NOT EXISTS business_search_content_cards_{event.lower()}
            AFTER {event} ON content_cards{condition} BEGIN
                INSERT INTO business_search_revisions(root, revision)
                SELECT DISTINCT f.root, 1 FROM file_refs f
                JOIN business_search_revisions r ON r.root=f.root
                WHERE f.card_key IN ({keys})
                ON CONFLICT(root) DO UPDATE SET revision=revision+1;
            END;
        """)
    return statements
