"""Read-only inventory of registered preprocessing roots and file references."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Any, BinaryIO, NoReturn, TypeGuard

from local_ai_hub.preprocess_status import _metadata_only_worktree_alias, project_directory_available


def reconcile_pages(project_pages: list[dict[str, Any]], rag_pages: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare authorized registry pages with RAG metadata, without opening any listed root."""
    from local_ai_hub.preprocess_project_page import validate_preprocess_projects_page

    def valid_id(value: object) -> TypeGuard[str]:
        return type(value) is str and bool(value.strip()) and "\x00" not in value

    def check_page(page: dict[str, Any]) -> None:
        if (type(page) is not dict or page.get("success") is not True
                or any(page.get(key, False) is not False for key in
                       ("partial", "outcome_unknown", "in_progress", "cancelled", "timed_out"))):
            raise ValueError("Unconfirmed inventory response")

    if type(project_pages) is not list or not project_pages or type(rag_pages) is not list or not rag_pages:
        raise ValueError("Both inventory page sets are required")
    registered: dict[str, dict[str, Any]] = {}
    roots = set()
    revision = total = None
    for page in project_pages:
        check_page(page)
        if (total is not None and len(registered) == total
                or validate_preprocess_projects_page(page, len(registered), 100, revision).get("success") is not True
                or page.get("revision_scope") != "authorized_registered_roots"
                or (page.get("truncated", False) is not False and not (
                    page["truncated"] is True and page.get("project_detail_level") == "summary"))
                or page.get("summary_scope") != "page" or page.get("invalid_count") != 0
                or page.get("registered_count") != page["total_projects"]
                or page.get("scope_complete", True) is not True
                or page.get("status_read_complete", True) is not True
                or total is not None and total != page["total_projects"]):
            raise ValueError("Incomplete or inconsistent project pages")
        revision, total = page["inventory_revision"], page["total_projects"]
        for row in page["projects"]:
            ws = row.get("workspace")
            if (not valid_id(ws) or ws in registered or row["root"] in roots
                    or row.get("status_read_complete", True) is not True
                    or not valid_id(row.get("status")) or not valid_id(row.get("content_state"))
                    or "root_available" not in row
                    or row["root_available"] is not None and type(row["root_available"]) is not bool):
                raise ValueError("Duplicate or incomplete project registration")
            roots.add(row["root"])
            registered[ws] = row
    if len(registered) != total:
        raise ValueError("Incomplete project inventory")

    indexed: dict[str, dict[str, Any]] = {}
    rag_total = None
    for page in rag_pages:
        check_page(page)
        rows = page.get("workspaces")
        if (type(rows) is not list or len(rows) > 100 or page.get("truncated", False) is not False
                or any(type(page.get(key)) is not int for key in ("total", "offset", "count"))
                or page["offset"] != len(indexed) or page["count"] != len(rows)
                or rag_total is not None and (len(indexed) == rag_total or page["total"] != rag_total)):
            raise ValueError("Incomplete or inconsistent RAG pages")
        rag_total = page["total"]
        end = len(indexed) + len(rows)
        if (end > rag_total or page.get("has_more") is not (end < rag_total)
                or "next_offset" not in page
                or (end < rag_total and (not rows or type(page["next_offset"]) is not int
                                         or page["next_offset"] != end))
                or (end == rag_total and page["next_offset"] is not None)):
            raise ValueError("Invalid RAG page boundary")
        for row in rows:
            if type(row) is not dict:
                raise ValueError("Malformed RAG workspace")
            ws = row.get("workspace_id")
            if (not valid_id(ws) or ws in indexed
                    or any(type(row.get(key)) is not int or row[key] < 0 for key in ("files", "chunks"))):
                raise ValueError("Duplicate or incomplete RAG workspace")
            if ws in registered:
                if (row.get("registration_status") != "registered" or row.get("root") != registered[ws]["root"]
                        or "root_available" in row and row["root_available"] is not registered[ws]["root_available"]):
                    raise ValueError("RAG registration or root differs")
            elif row.get("registration_status") != "unregistered":
                raise ValueError("RAG workspace absent from registration inventory")
            indexed[ws] = row
    if len(indexed) != rag_total:
        raise ValueError("Incomplete RAG inventory")

    aliases = {ws for ws, row in registered.items() if row["content_state"] == "metadata_only_alias"}
    missing = {ws for ws, row in registered.items() if row["root_available"] is False}
    unknown = {ws for ws, row in registered.items() if row["root_available"] is None}
    unavailable = (missing | unknown) & indexed.keys()
    unregistered = indexed.keys() - registered.keys()
    registered_with_rag = registered.keys() & indexed.keys()
    registered_without_rag = registered.keys() - indexed.keys()
    # Root availability takes precedence over the reported alias state.
    # These groups describe evidence only and confer no indexing or cleanup authority.
    categories = {
        "missing_root": missing,
        "unknown_root": unknown,
        "metadata_only_alias": aliases - missing - unknown,
        "other_available": registered.keys() - missing - unknown - aliases,
    }
    roster_review = {"unregistered_with_rag": sorted(unregistered)}
    roster_review.update({
        f"{category}_{presence}": sorted(workspaces & members)
        for category, workspaces in categories.items()
        for presence, members in (("with_rag", registered_with_rag),
                                  ("without_rag", registered_without_rag))
    })
    return {
        "roster_review": roster_review,
        "inventory_revision": revision, "registered_count": total, "rag_workspace_count": rag_total,
        "registered_with_rag_count": len(registered_with_rag),
        "metadata_only": sorted(aliases), "metadata_only_with_rag": sorted(aliases & indexed.keys()),
        "missing_roots": sorted(missing),
        "uninspectable_roots": sorted(unknown), "unavailable_with_rag": sorted(unavailable),
        "registered_without_rag": sorted(registered_without_rag),
        "unregistered_rag": sorted(unregistered),
        "retained_counts": {ws: {key: indexed[ws][key] for key in ("files", "chunks")}
                            for ws in sorted(unavailable | unregistered | (aliases & indexed.keys()))},
        "atomic_snapshot": False, "coverage_verified": False, "activation_allowed": False,
    }


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate field")
        result[key] = value
    return result


def _invalid_constant(_: str) -> NoReturn:
    raise ValueError("Invalid JSON number")


def _page_report(stream: BinaryIO) -> dict[str, Any]:
    limit = 8 * 1024 * 1024
    raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Input too large")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields, parse_constant=_invalid_constant)
    if type(data) is not dict or set(data) != {"project_pages", "rag_pages"}:
        raise ValueError("Expected project_pages and rag_pages")
    return reconcile_pages(data["project_pages"], data["rag_pages"])


def inventory(database: Path) -> list[dict[str, Any]]:
    uri = database.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        rows = connection.execute("""
            SELECT p.root,p.status,p.phase,COUNT(f.path),
                   SUM(CASE WHEN f.card_key IS NOT NULL AND f.card_key<>'' THEN 1 ELSE 0 END)
            FROM projects p LEFT JOIN file_refs f ON f.root=p.root
            GROUP BY p.root,p.status,p.phase ORDER BY p.root
        """).fetchall()
    result = []
    for root, status, phase, files, cards in rows:
        available = project_directory_available(root)
        metadata = _metadata_only_worktree_alias(root) if available is True else False
        result.append({"root": root, "status": status, "phase": phase,
                       "directory_available": available, "metadata_only_alias": metadata,
                       "file_references": files, "references_with_card_key": cards})
    return result


def rag_coverage(database: Path, rag_database: Path, *, seconds: float = 15,
                 classify_declarative: bool = False, vector_metadata: bool = False,
                 root: str | None = None) -> list[dict[str, Any]]:
    """Measure owned chunk presence for registered references without reading content.

    The supplied RAG database must be the selected store. Counts do not prove
    current source identity, embedding quality or successful retrieval.
    """
    deadline = time.perf_counter() + seconds
    if classify_declarative:
        from local_ai_hub.deterministic_build import DeterministicBuildMixin
    def connect(path: Path) -> sqlite3.Connection:
        return sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True, timeout=1)

    with closing(connect(database)) as projects, closing(connect(rag_database)) as rag:
        rows = projects.execute("""SELECT root,workspace,status,phase,paused,last_error,retry_after,
                                   inventory_request_generation,inventory_completed_generation
                                   FROM projects WHERE (? IS NULL OR root=?) ORDER BY root""", (root, root)).fetchall()
        result = []
        observed_at = time.time()
        for root, workspace, status, phase, paused, error, retry, requested, completed in rows:
            row = {"root": root, "status": status, "phase": phase, "rag_chunks_present": None,
                   "reference_coverage_complete": False, "registered_references": None,
                   "synced_references": None, "owned_chunked_references": None,
                   "synced_without_owned_chunks": None, "semantic_expected_without_chunks": None,
                   "declarative_without_chunks": None, "vector_metadata_complete_references": None,
                   "semantic_expected_without_vector_metadata": None, "vector_metadata_scope": None,
                   "vector_metadata_mixed_spaces": None,
                   "paused": bool(paused), "has_error_detail": bool(error),
                   "retry_scheduled": (retry or 0) > observed_at,
                   "inventory_pending": (requested or 0) > (completed or 0)}
            result.append(row)
            if not workspace or time.perf_counter() >= deadline:
                continue
            rag.set_progress_handler(lambda: int(time.perf_counter() >= deadline), 1000)
            try:
                # All pages for this root must observe the same RAG snapshot.
                # Registry and RAG observations remain independent.
                rag.execute("BEGIN")
                first_space: str | None = None
                mixed_spaces = False
                row["rag_chunks_present"] = rag.execute(
                    "SELECT 1 FROM chunks WHERE workspace=? LIMIT 1", (workspace,)
                ).fetchone() is not None
                projects.set_progress_handler(lambda: int(time.perf_counter() >= deadline), 1000)
                refs = projects.execute(
                    "SELECT path,content_hash,needs_hash,rag_hash FROM file_refs WHERE root=? ORDER BY path",
                    (root,),
                )
                total = synced = owned = synced_missing = semantic_missing = vector_complete = semantic_vector_missing = 0
                while batch := refs.fetchmany(400):
                    if time.perf_counter() >= deadline:
                        raise TimeoutError("RAG reference coverage budget exhausted")
                    paths = [item[0] for item in batch]
                    placeholders = ",".join("?" for _ in paths)
                    present = {item[0] for item in rag.execute(
                        f"""SELECT o.path FROM project_file_owners o
                            WHERE o.workspace=? AND o.root=? AND o.path IN ({placeholders})
                            AND EXISTS (SELECT 1 FROM chunks c WHERE c.workspace=o.workspace
                                AND c.path=o.path AND length(c.text)>0)""",
                        (workspace, root, *paths),
                    )}
                    vectors = set()
                    semantic = {path for path, content_hash, needs_hash, rag_hash in batch
                                if not needs_hash and content_hash and rag_hash == content_hash
                                and DeterministicBuildMixin.semantic_needed(root, path)} if classify_declarative else set()
                    if vector_metadata and present:
                        vector_paths = sorted(present & semantic if classify_declarative else present)
                    else:
                        vector_paths = []
                    if vector_paths:
                        slots = ",".join("?" for _ in vector_paths)
                        # Group by exact label, including invalid values, so
                        # a second space on the same path cannot be hidden by
                        # the per-path completeness filter. Never return vector
                        # bytes or label values in the report.
                        groups = rag.execute(
                            f"""SELECT path, embedding_space, MIN(CASE
                                    WHEN typeof(embedding)='blob' THEN
                                        length(embedding)>0 AND length(embedding)%4=0
                                    WHEN typeof(embedding)<>'text' THEN 0
                                    WHEN NOT json_valid(embedding) THEN 0
                                    ELSE json_array_length(embedding)>0 END)
                                FROM chunks WHERE workspace=? AND path IN ({slots})
                                GROUP BY path, embedding_space COLLATE BINARY""",
                            (workspace, *vector_paths),
                        )
                        seen: set[str] = set()
                        for vector_path, label, present_vector in groups:
                            valid = (type(label) is str and bool(label)
                                     and label.strip() == label and "\x00" not in label)
                            if valid:
                                if first_space is None:
                                    first_space = label
                                elif first_space != label:
                                    mixed_spaces = True
                            if vector_path in seen:
                                vectors.discard(vector_path)
                            elif valid and present_vector:
                                vectors.add(vector_path)
                            seen.add(vector_path)
                    for path, content_hash, needs_hash, rag_hash in batch:
                        is_synced = not needs_hash and bool(content_hash) and rag_hash == content_hash
                        total += 1
                        synced += int(is_synced)
                        owned += int(path in present)
                        vector_complete += int(path in vectors)
                        synced_missing += int(is_synced and path not in present)
                        if classify_declarative and is_synced:
                            needed = path in semantic
                            semantic_missing += int(needed and path not in present)
                            semantic_vector_missing += int(needed and path not in vectors)
                row.update(reference_coverage_complete=True, registered_references=total,
                           synced_references=synced, owned_chunked_references=owned,
                           synced_without_owned_chunks=synced_missing)
                if classify_declarative:
                    row.update(semantic_expected_without_chunks=semantic_missing,
                               declarative_without_chunks=synced_missing - semantic_missing)
                if vector_metadata:
                    row["vector_metadata_complete_references"] = vector_complete
                    if first_space is not None:
                        row["vector_metadata_mixed_spaces"] = mixed_spaces
                    row["vector_metadata_scope"] = "semantic_synced" if classify_declarative else "owned_references"
                    if classify_declarative:
                        row["semantic_expected_without_vector_metadata"] = semantic_vector_missing
            except (sqlite3.Error, TimeoutError) as exc:
                row["error_type"] = type(exc).__name__
            finally:
                rag.set_progress_handler(None, 0)
                projects.set_progress_handler(None, 0)
                rag.rollback()
        return result


def standalone_inventory(database: Path, rag_database: Path, *, seconds: float = 2.0) -> dict[str, Any]:
    """Compare standalone document keys with registrations, without reading payloads.

    These are two observations, not a cutover snapshot. A matching receipt key
    alone proves neither the original text nor the freshness of its hashes.
    """
    result = dict.fromkeys(("standalone_documents", "standalone_workspaces",
                            "unregistered_documents", "unregistered_workspaces",
                            "missing_origin_documents", "receipt_table_present"))
    result.update(status="unknown", atomic_snapshot=False, source_payload_verified=False,
                  coverage_verified=False, activation_allowed=False)
    if type(seconds) not in (int, float) or not 0 < seconds <= 30:
        return result
    deadline = time.monotonic() + seconds

    snapshots = {}

    def stamp(path: Path) -> tuple[int, int, int, bytes]:
        st = path.stat()
        with path.open("rb") as stream:
            header = stream.read(100)
        return st.st_ino, st.st_size, st.st_mtime_ns, header

    def sidecars(path: Path) -> tuple[bool, ...]:
        return tuple(path.with_name(path.name + suffix).exists() for suffix in ("-wal", "-shm", "-journal"))

    def connect(path: Path) -> sqlite3.Connection:
        path = path.resolve(strict=True)
        uri = path.as_uri() + "?mode=ro"
        before = stamp(path)
        wal, shm, journal = sidecars(path)
        if journal or wal != shm:
            raise ValueError("unconfirmed SQLite sidecars")
        if not wal and before[-1][18:20] == b"\x02\x02":
            # SQLite may create sidecars even for mode=ro. Only inspect a
            # quiescent WAL-format main file this way. Discard any result on
            # observed drift. An existing WAL must always be read by SQLite.
            snapshots[path] = before
            uri += "&immutable=1"
        con = sqlite3.connect(uri, uri=True, timeout=0)
        try:
            con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            con.execute("PRAGMA query_only=ON")
            con.execute("PRAGMA trusted_schema=OFF")
            con.execute("PRAGMA temp_store=MEMORY")
            con.execute("BEGIN")
            return con
        except BaseException:
            con.close()
            raise

    def valid(value: object) -> bool:
        return type(value) is str and bool(value.strip()) and "\x00" not in value

    try:
        with closing(connect(database)) as projects:
            if not projects.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='projects'").fetchone():
                return result
            registered: set[str] = set()
            for (workspace,) in projects.execute("SELECT workspace FROM projects LIMIT 10001"):
                if not valid(workspace) or workspace in registered or len(registered) >= 10000:
                    return result
                registered.add(workspace)
        with closing(connect(rag_database)) as rag:
            tables = {name for (name,) in rag.execute(
                "SELECT name FROM sqlite_schema WHERE type='table' AND name IN "
                "('rag_documents','project_file_owners','rag_original_sources')")}
            if not {"rag_documents", "project_file_owners"} <= tables:
                return result
            has_receipts = "rag_original_sources" in tables
            receipt_count = ("(SELECT COUNT(*) FROM rag_original_sources s "
                             "WHERE s.workspace=d.workspace AND s.path=d.path)" if has_receipts else "0")
            workspaces = set()
            count = missing = unregistered = 0
            for ws, path, copies, receipts in rag.execute(f"""
                    SELECT d.workspace,d.path,COUNT(*),{receipt_count}
                      FROM rag_documents d
                     WHERE NOT EXISTS (SELECT 1 FROM project_file_owners o
                                        WHERE o.workspace=d.workspace AND o.path=d.path)
                     GROUP BY d.workspace,d.path LIMIT 10001"""):
                if (not valid(ws) or not valid(path) or copies != 1
                        or receipts not in (0, 1) or count >= 10000):
                    return result
                count += 1
                workspaces.add(ws)
                missing += receipts == 0
                unregistered += ws not in registered
        if time.monotonic() >= deadline or any(
                any(sidecars(path)) or stamp(path) != before for path, before in snapshots.items()):
            return result
        return {**result, "status": "observed", "standalone_documents": count,
                "standalone_workspaces": len(workspaces), "unregistered_documents": unregistered,
                "unregistered_workspaces": len(workspaces - registered),
                "missing_origin_documents": missing, "receipt_table_present": has_receipts}
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        return result


def stored_vector_witness(database: Path, rag_database: Path, root: str, *, seconds: float = 5) -> dict[str, Any]:
    """Score at most 32 stored vectors in one registered workspace and space.

    The query is a stored vector, not an embedding generated by the active
    model. This does not verify public search, route qualification or quality.
    """
    deadline = time.monotonic() + seconds
    # Root selects a registered workspace. That workspace can also contain
    # standalone submissions or paths belonging to a different project.
    result = {"scope": "stored_vector_scoring_only", "status": "unknown",
              "sample_scope": "workspace_and_embedding_space",
              "project_coverage_verified": False, "source_ownership_verified": False}
    try:
        import numpy as np
        from local_ai_hub.rag_centroids import _decode_centroid_vector, _fine_cosine_scores

        def decode(raw: object, expected: int | None = None) -> Any:
            if isinstance(raw, bytes):
                size, extra = divmod(len(raw), 4)
                if extra:
                    return None
            elif isinstance(raw, str):
                try:
                    values = json.loads(raw)
                except (ValueError, RecursionError):
                    return None
                # NumPy also accepts booleans, numeric strings and nested
                # lists. Those are not valid stored embedding coordinates.
                if type(values) is not list or any(type(v) not in (int, float) for v in values):
                    return None
                size = len(values)
            else:
                return None
            if not 0 < size <= 8192 or (expected is not None and size != expected):
                return None
            with np.errstate(over="ignore", invalid="ignore"):
                decoded = _decode_centroid_vector(raw, size, np)
                if decoded is None or not 0.99 <= float(np.linalg.norm(decoded)) <= 1.01:
                    return None
            return decoded

        def connect(path: Path) -> sqlite3.Connection:
            con = sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True, timeout=1)
            con.execute("PRAGMA query_only=ON")
            con.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
            return con

        with closing(connect(database)) as projects:
            row = projects.execute("SELECT workspace FROM projects WHERE root=?", (root,)).fetchone()
        if not row or not row[0]:
            return {**result, "status": "project_not_registered"}
        # Keep both reads in the same snapshot. Oversized values remain
        # part of the sample count without materializing them in Python.
        payload = "CASE WHEN length(CAST(embedding AS BLOB)) <= 524288 THEN embedding END"
        with closing(connect(rag_database)) as rag:
            rag.execute("BEGIN")
            first = rag.execute(
                f"SELECT embedding_space,{payload} FROM chunks WHERE workspace=? "
                "AND embedding IS NOT NULL AND embedding_space<>'' LIMIT 1", (row[0],),
            ).fetchone()
            if not first:
                return {**result, "status": "no_stored_vectors"}
            space, raw = first
            if type(space) is not str or not space or space.strip() != space or "\x00" in space:
                return {**result, "status": "invalid_embedding_space"}
            query = decode(raw)
            if query is None:
                return {**result, "status": "invalid_query_vector"}
            dimension = int(query.size)
            rows = rag.execute(
                f"SELECT {payload} FROM chunks WHERE workspace=? AND embedding_space COLLATE BINARY=? "
                "AND embedding IS NOT NULL LIMIT 32", (row[0], first[0]),
            ).fetchall()
        vectors = [v for (raw,) in rows if (v := decode(raw, dimension)) is not None]
        if not vectors:
            return {**result, "status": "no_valid_vectors"}
        scores = _fine_cosine_scores(np.stack([query, *vectors]), query)
        return {**result, "status": "scored", "sample_rows": len(rows),
                "valid_vectors": len(vectors), "dimension": dimension,
                "self_score": float(scores[0]), "self_is_top": bool(scores[0] >= np.max(scores) - 1e-5),
                "finite_scores": bool(np.isfinite(scores).all())}
    except (ImportError, OSError, sqlite3.Error, TypeError, ValueError, OverflowError) as exc:
        return {**result, "error_class": type(exc).__name__}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, nargs="?")
    parser.add_argument("--reconcile-pages", action="store_true",
                        help="Compare project_pages and rag_pages from a single JSON object on stdin")
    parser.add_argument("--rag-database", type=Path, help="Check persisted RAG chunk presence for registered workspaces")
    parser.add_argument("--classify-declarative", action="store_true",
                        help="Classify missing chunks assuming deterministic declarative skipping is enabled")
    parser.add_argument("--vector-metadata", action="store_true",
                        help="Inspect stored chunk vector presence and space labels without loading models")
    parser.add_argument("--root", help="Limit the RAG audit to one exact registered root")
    parser.add_argument("--standalone-inventory", action="store_true",
                        help="Count standalone documents and missing receipt keys across all workspaces")
    parser.add_argument("--stored-vector-witness", action="store_true",
                        help="Score one stored space in the workspace selected by --root; "
                             "project ownership and coverage remain unverified")
    args = parser.parse_args()
    if args.standalone_inventory:
        if (not args.database or not args.rag_database or args.root is not None or args.reconcile_pages
                or args.stored_vector_witness or args.classify_declarative or args.vector_metadata):
            parser.error("--standalone-inventory requires only the registry and --rag-database")
        report = standalone_inventory(args.database, args.rag_database)
        print(json.dumps(report, indent=2))
        if report["status"] != "observed":
            raise SystemExit(2)
        return
    if args.reconcile_pages:
        if (args.database or args.rag_database or args.root is not None or args.stored_vector_witness
                or args.classify_declarative or args.vector_metadata):
            parser.error("--reconcile-pages cannot be combined with database options")
        try:
            report = _page_report(sys.stdin.buffer)
        except (ValueError, RecursionError, OSError):
            parser.error("Invalid or incomplete inventory pages")
        print(json.dumps(report, indent=2))
        return
    if not args.database:
        parser.error("database is required unless using --reconcile-pages")
    if not args.rag_database and (args.root is not None or args.vector_metadata or args.classify_declarative):
        parser.error("--root, --vector-metadata and --classify-declarative require --rag-database")
    if args.stored_vector_witness:
        if args.vector_metadata or args.classify_declarative:
            parser.error("--stored-vector-witness cannot be combined with coverage options")
        if not args.rag_database or not args.root:
            parser.error("--stored-vector-witness requires --rag-database and --root")
        print(json.dumps(stored_vector_witness(args.database, args.rag_database, args.root),
                         ensure_ascii=False, indent=2))
        return
    result = rag_coverage(args.database, args.rag_database, classify_declarative=args.classify_declarative,
                          vector_metadata=args.vector_metadata, root=args.root) if args.rag_database else inventory(args.database)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
