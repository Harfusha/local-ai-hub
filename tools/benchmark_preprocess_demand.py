"""Measure synthetic or repository-sampled file-card scheduling.

Repository mode also measures deterministic useful-context packing; no model inference runs.
It reads a bounded set of small source files and stores the fixture outside the checkout.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sqlite3
import statistics
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path

from local_ai_hub.preprocess import ProjectPreprocessor, _ensure_file_refs_revision_tracking
from local_ai_hub import preprocess_lexical
from local_ai_hub.repo_tools import RepositoryTools


_TEXT_SUFFIXES = {".css", ".html", ".js", ".json", ".jsx", ".md", ".ps1", ".py", ".rst",
                  ".sh", ".sql", ".toml", ".ts", ".tsx", ".txt", ".yaml", ".yml"}
_SKIP_DIRS = {
    ".git", ".local-ai-hub", ".local-ai-hub-superpowers", ".merge-checks", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".serena", ".superpowers", ".t03-sync-checks", ".venv",
              "__pycache__", "build", "dist", "node_modules", "target", "venv"}
_MAX_REPOSITORY_BYTES = 64 * 1024 * 1024
_MAX_REPOSITORY_ENTRIES = 50_000


class _Learner:
    def __init__(self, enabled: bool, query: str = "rare_demand"):
        self.enabled = enabled
        self.query = query

    def hot_queries(self, root, limit):
        return [self.query] if self.enabled else []


def _read_learned_query(learning_db: str | Path, root: str) -> str:
    requested_root = Path(root).expanduser()
    if (requested_root.is_symlink()
            or getattr(os.path, "isjunction", lambda _path: False)(str(requested_root))
            or not requested_root.is_dir()):
        raise ValueError("root must be an existing, non-symlink directory")
    resolved_root = str(requested_root.resolve(strict=True))

    requested_db = Path(learning_db).expanduser()
    if (requested_db.is_symlink()
            or getattr(os.path, "isjunction", lambda _path: False)(str(requested_db))
            or not requested_db.is_file()):
        raise ValueError("learning database must be an existing, non-symlink file")
    database_uri = f"{requested_db.resolve(strict=True).as_uri()}?mode=ro"
    with closing(sqlite3.connect(database_uri, uri=True)) as con:
        row = con.execute(
            "SELECT query FROM intents WHERE root=? ORDER BY hits DESC,last_seen DESC LIMIT 1",
            (resolved_root,),
        ).fetchone()
    if row is None or not isinstance(row[0], str) or not row[0].strip():
        raise ValueError("learning database has no query for this repository root")
    return row[0]


def _repository_fixture(root: str, max_files: int) -> tuple[str, list[tuple], list[tuple], dict]:
    requested = Path(root).expanduser()
    if (requested.is_symlink()
            or getattr(os.path, "isjunction", lambda _path: False)(str(requested))
            or not requested.is_dir()):
        raise ValueError("root must be an existing, non-symlink directory")
    resolved = requested.resolve(strict=True)
    repo_root = str(resolved)
    file_rows: list[tuple] = []
    fts_rows: list[tuple] = []
    total_bytes = 0
    entries_examined = 0
    entry_scan_capped = False
    for directory, dirs, names in os.walk(resolved, topdown=True, followlinks=False):
        current = Path(directory)
        entries_examined += len(dirs) + len(names)
        if entries_examined > _MAX_REPOSITORY_ENTRIES:
            entry_scan_capped = True
            break
        dirs[:] = sorted(name for name in dirs
                         if name.lower() not in _SKIP_DIRS
                         and not (current / name).is_symlink()
                         and not getattr(os.path, "isjunction", lambda _path: False)(str(current / name)))
        for name in sorted(names):
            path = current / name
            if path.suffix.lower() not in _TEXT_SUFFIXES or path.is_symlink():
                continue
            try:
                size = path.stat(follow_symlinks=False).st_size
                if size > 180_000 or total_bytes + size > _MAX_REPOSITORY_BYTES:
                    continue
                content = path.read_bytes().decode("utf-8")
            except (OSError, UnicodeError):
                continue
            if "\x00" in content:
                continue
            relative = path.relative_to(resolved).as_posix()
            file_rows.append((repo_root, relative, size, None, 0))
            fts_rows.append((repo_root, relative, content))
            total_bytes += size
            if len(file_rows) >= max_files:
                break
        if (entry_scan_capped or len(file_rows) >= max_files
                or total_bytes >= _MAX_REPOSITORY_BYTES):
            break
    if len(file_rows) < 2:
        raise ValueError("root yielded fewer than two bounded text files")
    return repo_root, file_rows, fts_rows, {
        "directory_entries_examined": entries_examined,
        "entry_scan_capped": entry_scan_capped,
        "file_limit_reached": len(file_rows) >= max_files,
    }


def _p95(samples: list[float]) -> float:
    ordered = sorted(samples)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def run(files: int = 4096, batch_size: int = 64, *, root: str | None = None,
        query: str = "rare_demand", query_source: str = "explicit") -> dict:
    if files < 2 or batch_size < 2:
        raise ValueError("files and batch_size must be at least two")
    if query_source not in {"explicit", "learned"}:
        raise ValueError("query_source must be explicit or learned")
    if root is not None and (not query.strip() or len(query) > 120):
        raise ValueError("query must be non-empty and at most 120 characters in repository mode")
    with tempfile.TemporaryDirectory(prefix="hub-demand-benchmark-") as directory:
        db = Path(directory) / "fixture.sqlite"
        if root is None:
            repo_root = str(Path(directory) / "repo")
            file_rows = [(repo_root, f"file_{i:06}.py", 10, None, 0) for i in range(files)]
            fts_rows = [(repo_root, row[1], "rare_demand" if i == files - 1 else "ordinary")
                        for i, row in enumerate(file_rows)]
            hot_files = {f"file_{files - 1:06}.py"}
            scope = "synthetic file-card queue selection, no model inference"
            sample = {}
        else:
            repo_root, file_rows, fts_rows, sample = _repository_fixture(root, files)
            terms = RepositoryTools({})._terms(query)[:8]
            if not terms:
                raise ValueError("query contains no searchable terms")
            expression = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
            with closing(sqlite3.connect(db)) as con:
                preprocess_lexical._create_shared_schema(con, "source_fts")
                preprocess_lexical.insert_fts_rows(con, fts_rows)
                hot_files = {str(row[0]) for row in con.execute(
                    "SELECT path FROM source_fts WHERE root=? AND source_fts MATCH ?", (repo_root, expression)
                )}
                con.commit()
            if not hot_files:
                raise ValueError("query matched no files in the bounded repository sample")
            scope = "repository queue selection and deterministic context_pack_paths, no model inference"
        indexed_sources = [(key, path, hashlib.sha256(text.encode("utf-8")).hexdigest(), text)
                           for key, path, text in fts_rows]
        hashes = {(key, path): digest for key, path, digest, _ in indexed_sources}
        with closing(sqlite3.connect(db)) as con:
            con.execute("""CREATE TABLE file_refs(root TEXT,path TEXT,size INTEGER,card_key TEXT,last_accessed_at REAL,
<<<<<<< HEAD
<<<<<<< HEAD
                                                  content_hash TEXT,needs_hash INTEGER,
                                                  centrality_score REAL NOT NULL DEFAULT 0,
=======
                                                  content_hash TEXT,needs_hash INTEGER,centrality_score REAL DEFAULT 0,
>>>>>>> origin/feat/git-change-intelligence
                                                  PRIMARY KEY(root,path))""")
=======
                                                  content_hash TEXT,needs_hash INTEGER,centrality_score REAL DEFAULT 0,PRIMARY KEY(root,path))""")
>>>>>>> origin/feat/verified-execution-engine
            con.execute("CREATE TABLE source_index(root TEXT,path TEXT,content_hash TEXT,text TEXT,PRIMARY KEY(root,path))")
            if root is None:
                preprocess_lexical._create_shared_schema(con, "source_fts")
                preprocess_lexical.insert_fts_rows(con, fts_rows)
            con.executemany("INSERT INTO source_index VALUES(?,?,?,?)", indexed_sources)
<<<<<<< HEAD
            _ensure_file_refs_revision_tracking(con)
<<<<<<< HEAD
            con.executemany("INSERT INTO file_refs(root,path,size,card_key,last_accessed_at,content_hash,needs_hash) VALUES(?,?,?,?,?,?,0)",
=======
            con.executemany("INSERT INTO file_refs VALUES(?,?,?,?,?,?,0,0)",
>>>>>>> origin/feat/git-change-intelligence
=======
            _ensure_file_refs_revision_tracking(con, allow_create=True)
            con.executemany("INSERT INTO file_refs(root,path,size,card_key,last_accessed_at,content_hash,needs_hash) VALUES(?,?,?,?,?,?,0)",
>>>>>>> origin/feat/verified-execution-engine
                            ((*row, hashes[(row[0], row[1])]) for row in file_rows))
            con.commit()

        def connect():
            con = sqlite3.connect(db)
            con.row_factory = sqlite3.Row
            return con

        pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
        pre._connect, pre._db_lock = connect, threading.RLock()
        pre._demand_priority_cache, pre._demand_priority_lock = {}, threading.Lock()
        pre.cfg, pre.repo_tools = {}, RepositoryTools({})
        hot = sorted(hot_files)[0]
        output = {"scope": scope, "files": len(file_rows), "batch_size": batch_size,
                  "query_match_count": len(hot_files), "useful_context_verified": False,
                  "cache_revision_tracking": True, "useful_context_work_saved": None}
        if root is not None:
            output.update({"repository": Path(repo_root).name, "query_source": query_source,
                           "query_length": len(query),
                           "query_sha256": hashlib.sha256(query.encode("utf-8")).hexdigest(),
                           "sampled_bytes": sum(row[2] for row in file_rows),
                           "sampled_files": len(file_rows), **sample})
            if query_source == "explicit":
                output["query"] = query
        for name, enabled in (("baseline", False), ("demand", True)):
            with closing(connect()) as con:
                con.execute("UPDATE file_refs SET card_key=NULL")
                con.commit()
            pre.learner = _Learner(enabled, query if root is not None else "rare_demand")
            samples = []
            batches = 0
            batches_to_hot = None
            batches_to_first_hot = None
            regular_first = 0
            hot_first = 0
            completed = set()
            batches_to_useful_context = None
            files_to_useful_context = None
            useful_context_evidence_count = None
            useful_context_chars = None
            elapsed_to_useful_context_ms = None
            context_pack_elapsed_ms = 0.0
            context_pack_ms_to_useful_context = None
            run_started = time.perf_counter()
            while True:
                start = time.perf_counter()
                selected = [str(row["path"]) for row in pre._find_next_files(repo_root, batch_size)]
                samples.append((time.perf_counter() - start) * 1000)
                if not selected:
                    break
                batches += 1
                if batches == 1:
                    hot_first = sum(path in hot_files for path in selected)
                    regular_first = len(selected) - hot_first
                if hot_files.intersection(selected) and batches_to_first_hot is None:
                    batches_to_first_hot = batches
                if hot in selected:
                    batches_to_hot = batches
                if root is not None and batches_to_useful_context is None:
                    context_started = time.perf_counter()
                    context_result = pre.repo_tools.context_pack_paths(
                        repo_root, query, selected, max_tokens=1800, top_k=min(10, len(selected)),
                    )
                    context_pack_elapsed_ms += (time.perf_counter() - context_started) * 1000
                    if not isinstance(context_result, dict):
                        context_result = {}
                    evidence = context_result.get("evidence")
                    context = context_result.get("context")
                    if (context_result.get("success") is True and isinstance(evidence, list)
                            and evidence and isinstance(context, str) and context.strip()):
                        batches_to_useful_context = batches
                        files_to_useful_context = len(completed) + len(selected)
                        useful_context_evidence_count = len(evidence)
                        useful_context_chars = len(context)
                        elapsed_to_useful_context_ms = (time.perf_counter() - run_started) * 1000
                        context_pack_ms_to_useful_context = context_pack_elapsed_ms
                completed.update(selected)
                with closing(connect()) as con:
                    con.executemany("UPDATE file_refs SET card_key='done' WHERE root=? AND path=?", ((repo_root, path) for path in selected))
                    con.commit()
            if not hot_files.issubset(completed):
                raise RuntimeError("one or more hot files were never selected")
            output[name] = {"batches_to_hot": batches_to_hot,
                            "batches_to_first_query_match": batches_to_first_hot,
                            "query_matches_selected_first_batch": hot_first,
                            "batches_to_complete": batches,
                            "completed_files": len(completed), "unprocessed_files": len(file_rows) - len(completed),
                            "regular_files_in_first_batch": regular_first,
                            "selection_median_ms": statistics.median(samples),
                            "selection_p95_ms": _p95(samples), "selection_samples_ms": samples}
            if root is not None:
                output[name].update({
                    "batches_to_first_useful_context": batches_to_useful_context,
                    "files_processed_to_useful_context": files_to_useful_context,
                    "useful_context_evidence_count": useful_context_evidence_count,
                    "useful_context_chars": useful_context_chars,
                    "elapsed_ms_to_useful_context": elapsed_to_useful_context_ms,
                    "context_pack_ms_to_useful_context": context_pack_ms_to_useful_context,
                })
        if root is not None:
            baseline_context = output["baseline"]["batches_to_first_useful_context"]
            demand_context = output["demand"]["batches_to_first_useful_context"]
            baseline_files = output["baseline"]["files_processed_to_useful_context"]
            demand_files = output["demand"]["files_processed_to_useful_context"]
            output["useful_context_verified"] = all(
                value is not None
                for value in (baseline_context, demand_context, baseline_files, demand_files)
            )
            if output["useful_context_verified"]:
                output["useful_context_work_saved"] = {
                    "batches": baseline_context - demand_context,
                    "files": baseline_files - demand_files,
                }
        return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=4096)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--root", help="measure a bounded sample of text files from this repository")
    parser.add_argument("--query", help="explicit demand query in repository mode")
    parser.add_argument("--learning-db", type=Path,
                        help="read top learned query for --root from this existing SQLite database")
    args = parser.parse_args()
    if args.learning_db is not None and (args.root is None or args.query is not None):
        parser.error("--learning-db requires --root and cannot be combined with --query")
    if args.query is not None and not args.query.strip():
        parser.error("--query must be non-empty")
    query_source = "learned" if args.learning_db is not None else "explicit"
    try:
        query = (_read_learned_query(args.learning_db, args.root) if args.learning_db is not None
                 else args.query if args.query is not None else "ProjectPreprocessor")
    except (OSError, sqlite3.DatabaseError, ValueError) as exc:
        parser.error(f"learned query selection failed: {type(exc).__name__}")
    print(json.dumps(run(args.files, args.batch_size, root=args.root, query=query,
                         query_source=query_source), indent=2))


if __name__ == "__main__":
    main()
