from __future__ import annotations

import hashlib
import json
import sqlite3
import stat
from typing import Any, Literal
from uuid import uuid4

from .preprocess_state import PreprocessState
from .business_search_revision import delete_removed_business_paths, delete_superseded_business_pages
from .preprocess_code_index import code_index_progress_stats

_INVENTORY_PROCESS = uuid4().hex


def _inventory_snapshot(row: dict[str, Any], current: sqlite3.Row) -> dict[str, Any] | None:
    """Bind partial requests before scanning, without replacing an explicit stale identity."""
    identity = ("registered_at", "workspace", "generation", "phase", "inventory_completed_generation")
    if any(key in row and row[key] != current[key] for key in identity):
        return None
    return {**row, **{key: current[key] for key in identity}}


def _inventory_current(con: Any, row: dict[str, Any], request_generation: int | None = None) -> bool:
    from .preprocess_phases import _SNAPSHOT_GUARD, _snapshot_args
    where = _SNAPSHOT_GUARD
    params = _snapshot_args(row)
    if request_generation is not None:
        where += " AND inventory_request_generation=?"
        params += (request_generation,)
    return con.execute("SELECT 1 FROM projects WHERE " + where, params).fetchone() is not None


def _page_identity(row: dict[str, Any], policy: str) -> str:
    # Old policy-only pages must restart even when a replacement uses the same policy.
    from .preprocess_phases import _snapshot_args
    return hashlib.sha256(json.dumps([policy, *_snapshot_args(row)]).encode()).hexdigest()


class PreprocessInventoryMixin(PreprocessState):
    def _park_oversized_inventory(self, row: dict[str, Any], request_generation: int) -> None:
        root = str(row["root"])
        # No safe progress is possible with this listing. Wait for a source
        # change or explicit request, without overwriting a newer request.
        self._set_project(root, phase="inventory", status="waiting", retry_after=0,
                          next_check_at=0, last_error="inventory_incomplete:oversized_file",
                          _expected_snapshot=row, _expected_inventory_generation=request_generation)

    def _publish_paged_inventory(self, row: dict[str, Any], settings: Any, context: Any,
                                 request_generation: int, recheck_pending: bool, force: bool) -> bool:
        """Publish verified metadata and ref changes in one writer transaction."""
        from . import preprocess as services_module
        root = str(row["root"])
        if not context.config_is_current():
            return False
        with self._dirty_lock:
            if self._dirty_paths.get(root):
                return True

        def encoded(value: Any) -> bytes:
            return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")

        def publish(con: Any) -> bool | Literal["size_gap_with_missing_refs"]:
            state = con.execute("SELECT * FROM inventory_page_state WHERE root=?", (root,)).fetchone()
            if (state is None or state["pass"] != 3 or state["owner"] != _INVENTORY_PROCESS
                    or state["policy"] != _page_identity(row, context.config_digest)
                    or state["request_generation"] != request_generation
                    or not _inventory_current(con, row, request_generation)):
                return False
            size_gap = bool(state["size_gap"])
            if size_gap:
                # Missing rows may be oversized rather than deleted. Preserve
                # every old reference until a complete inventory can prove removal.
                missing = con.execute("""SELECT 1 FROM file_refs f WHERE f.root=? AND NOT EXISTS
                    (SELECT 1 FROM inventory_page_rows p WHERE p.root=f.root AND p.path=f.path) LIMIT 1""",
                    (root,)).fetchone()
                count = con.execute("SELECT COUNT(*) FROM inventory_page_rows WHERE root=?", (root,)).fetchone()[0]
                if missing is not None or not count:
                    con.execute("DELETE FROM inventory_page_rows WHERE root=?", (root,))
                    con.execute("DELETE FROM inventory_page_state WHERE root=?", (root,))
                    return "size_gap_with_missing_refs"
            # Match the ordinary structural hash without materializing the tree.
            structure_fields = {
                "models": {k: self.config.get("models", {}).get(k) for k in ("fast_code", "heavy_code", "reasoning")},
                "analyzer": services_module.PREPROCESS_ANALYZER_VERSION,
                "project_config": context.config_digest,
                "project_type": getattr(settings, "project_type", None),
                "solution_path": getattr(settings, "solution_path", None),
                "language_overrides": getattr(settings, "language_overrides", {}),
            }
            structural = hashlib.sha256()
            structural.update(b"{")
            for index, key in enumerate(sorted((*structure_fields, "structure"))):
                if index:
                    structural.update(b",")
                structural.update(encoded(key) + b":")
                if key != "structure":
                    structural.update(encoded(structure_fields[key]))
                    continue
                structural.update(b"[")
                for n, item in enumerate(con.execute(
                        "SELECT path FROM inventory_page_rows WHERE root=? ORDER BY path", (root,))):
                    if n:
                        structural.update(b",")
                    path = str(item["path"])
                    structural.update(encoded((path, services_module.Path(path).suffix.lower())))
                structural.update(b"]")
            structural.update(b"}")
            structural_hash = structural.hexdigest()
            inventory_hash = hashlib.sha256(b"[")
            for n, item in enumerate(con.execute(
                    "SELECT path,size,mtime_ns FROM inventory_page_rows WHERE root=? ORDER BY path", (root,))):
                if n:
                    inventory_hash.update(b",")
                inventory_hash.update(encoded((item["path"], item["size"], item["mtime_ns"])))
            inventory_hash.update(b"]")
            changed_sql = """SELECT p.path FROM inventory_page_rows p LEFT JOIN file_refs f
                ON f.root=p.root AND f.path=p.path WHERE p.root=? AND
                (f.path IS NULL OR COALESCE(f.size,0)<>p.size OR COALESCE(f.mtime_ns,0)<>p.mtime_ns)
                UNION SELECT f.path FROM file_refs f WHERE f.root=? AND NOT EXISTS
                (SELECT 1 FROM inventory_page_rows p WHERE p.root=f.root AND p.path=f.path)"""
            changed_count = int(con.execute("SELECT COUNT(*) FROM (" + changed_sql + ")", (root, root)).fetchone()[0])
            changed_paths = [r[0] for r in con.execute(changed_sql + " ORDER BY 1 LIMIT 256", (root, root))]
            # Conservatively invalidate generation on a changed inventory. Preserve
            # existing content/card identities; hashing verifies every paged ref.
            major = bool(force or changed_count or row.get("structural_hash") not in {None, structural_hash})
            generation = int(row["generation"] or 0) + int(major)
            now = services_module.time.time()
            while True:
                removed = [r[0] for r in con.execute("""SELECT f.path FROM file_refs f WHERE f.root=? AND NOT EXISTS
                    (SELECT 1 FROM inventory_page_rows p WHERE p.root=f.root AND p.path=f.path) LIMIT 256""", (root,))]
                if not removed:
                    break
                for path in removed:
                    con.execute("DELETE FROM file_refs WHERE root=? AND path=?", (root, path))
                    con.execute("DELETE FROM source_index WHERE root=? AND path=?", (root, path))
                    self._delete_fts_rows(con, "root=? AND path=?", (root, path))
                delete_removed_business_paths(con, root, removed)
            con.execute("""INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,rag_hash,generation,card_key,updated_at)
                SELECT root,path,'',size,mtime_ns,1,'',?,NULL,? FROM inventory_page_rows WHERE root=?
                ON CONFLICT(root,path) DO UPDATE SET size=excluded.size,mtime_ns=excluded.mtime_ns,
                needs_hash=1,generation=excluded.generation,updated_at=excluded.updated_at""",
                (generation, now, root))
            stats = services_module.json_dumps({"changed_files": changed_count, "changed_paths": changed_paths,
                "major_change": major, "incremental_watcher": False, "inventory_content_recheck": True,
                **({"inventory_size_gap": True} if size_gap else {})})
            if not context.config_is_current():
                raise RuntimeError("project_policy_changed_during_inventory")
            with self._dirty_lock:
                if self._dirty_paths.get(root):
                    raise RuntimeError("watcher_changed_during_inventory")
            con.execute("""UPDATE projects SET phase='hash',status=CASE WHEN paused=1 THEN status ELSE 'running' END,
                generation=?,force_refresh=CASE WHEN inventory_request_generation>? THEN force_refresh ELSE ? END,
                inventory_completed_generation=MAX(inventory_completed_generation,?),inventory_hash=?,structural_hash=?,
                last_error=NULL,retry_after=0,stats_json=?,updated_at=? WHERE root=?""",
                (generation, request_generation, int(force), request_generation, inventory_hash.hexdigest(),
                 structural_hash, stats, now, root))
            con.execute("DELETE FROM inventory_page_rows WHERE root=?", (root,))
            con.execute("DELETE FROM inventory_page_state WHERE root=?", (root,))
            return True
        published = self._write_retry(publish, actor_priority=0)
        if published == "size_gap_with_missing_refs":
            self._park_oversized_inventory(row, request_generation)
            return False
        if published:
            self._invalidate_status_cache()
        return bool(published)

    def _paged_inventory_active(self, root: str) -> bool:
        from . import preprocess as services_module
        with self._db_lock, services_module.closing(self._connect()) as con:
            exists = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='inventory_page_state'"
            ).fetchone()
            return bool(exists and con.execute(
                "SELECT 1 FROM inventory_page_state WHERE root=?", (root,)
            ).fetchone())

    def _step_paged_inventory(self, row: dict[str, Any], *, settings: Any, context: Any,
                              request_generation: int, dirty_paths: set[str],
                              recheck_pending: bool, force: bool) -> bool:
        """Stage and independently verify bounded metadata pages before touching refs."""
        from . import preprocess as services_module
        root = str(row["root"])
        digest = _page_identity(row, context.config_digest)
        # The regular inventory augments these through separate filesystem scans.
        # Until those scans have a completeness contract, never infer deletions.
        extra_extensions = set(getattr(settings, "text_extensions", ()))
        for override in getattr(settings, "language_overrides", {}).values():
            extra_extensions.update(override.get("text_extensions", ()))
        known_extensions = set(getattr(self.repo_tools, "extensions", ()))
        if (getattr(settings, "force_include_paths", ())
                or any(action == "include" for action in getattr(settings, "path_overrides", {}).values())
                or {str(ext).lower() for ext in extra_extensions} - known_extensions):
            retry_at = services_module.time.time() + 300
            self._set_project(root, status="error", phase="inventory", retry_after=retry_at,
                              next_check_at=retry_at, last_error="inventory_incomplete:paged_policy_unsupported",
                              _expected_snapshot=row, _expected_inventory_generation=request_generation)
            return False

        def initialize(con: Any) -> None:
            con.execute("""CREATE TABLE IF NOT EXISTS inventory_page_state(
                root TEXT PRIMARY KEY, policy TEXT NOT NULL, request_generation INTEGER NOT NULL,
                pass INTEGER NOT NULL, cursor TEXT NOT NULL, verified INTEGER NOT NULL,
                rehash INTEGER NOT NULL, owner TEXT NOT NULL, size_gap INTEGER NOT NULL)""")
            con.execute("""CREATE TABLE IF NOT EXISTS inventory_page_rows(
                root TEXT NOT NULL, path TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
                PRIMARY KEY(root,path))""")
        self._write_retry(initialize, actor_priority=0)
        with self._db_lock, services_module.closing(self._connect()) as con:
            state = con.execute("SELECT * FROM inventory_page_state WHERE root=?", (root,)).fetchone()
        if (state is None or state["policy"] != digest or state["request_generation"] != request_generation
                or dirty_paths):
            # A request generation or watcher event can invalidate already verified pages.
            rehash = bool(dirty_paths or recheck_pending or (state and state["rehash"]))
            def reset(con: Any) -> bool:
                if not _inventory_current(con, row, request_generation):
                    return False
                con.execute("DELETE FROM inventory_page_rows WHERE root=?", (root,))
                con.execute("""INSERT OR REPLACE INTO inventory_page_state
                    (root,policy,request_generation,pass,cursor,verified,rehash,owner,size_gap) VALUES(?,?,?,1,'',0,?,?,0)""",
                    (root, digest, request_generation, int(rehash), _INVENTORY_PROCESS))
                return True
            if not self._write_retry(reset, actor_priority=0):
                return False
            pass_number, cursor, verified = 1, "", 0
        else:
            pass_number, cursor, verified = int(state["pass"]), str(state["cursor"]), int(state["verified"])
            if state["owner"] != _INVENTORY_PROCESS:
                # Changes while the process was down have no watcher evidence.
                # Resume collection, but always restart verification from the beginning.
                if pass_number >= 2:
                    pass_number, cursor, verified = 2, "", 0
                def adopt(con: sqlite3.Connection) -> bool:
                    if not _inventory_current(con, row, request_generation):
                        return False
                    return con.execute(
                        "UPDATE inventory_page_state SET pass=?,cursor=?,verified=?,owner=? "
                        "WHERE root=? AND policy=? AND request_generation=? AND owner=?",
                        (pass_number, cursor, verified, _INVENTORY_PROCESS, root, digest,
                         request_generation, state["owner"]),
                    ).rowcount == 1
                if not self._write_retry(adopt, actor_priority=0):
                    return False

        if pass_number == 3:
            return self._publish_paged_inventory(row, settings, context, request_generation, recheck_pending, force)
        page = self.repo_tools.file_inventory_metadata_page(root, after_path=cursor, page_size=256)
        if not page.get("success") or not page.get("page_valid"):
            reasons = ",".join(page.get("inventory_status", {}).get("reasons", [])) or "page_unavailable"
            retry_at = services_module.time.time() + 300
            self._set_project(root, status="error", phase="inventory", retry_after=retry_at,
                              next_check_at=retry_at, last_error="inventory_incomplete:" + reasons,
                              _expected_snapshot=row, _expected_inventory_generation=request_generation)
            return False
        if not context.config_is_current():
            return False
        policy = services_module.ProjectPathPolicy(root, settings)
        items = []
        for item in page["files"]:
            path, size = str(item["path"]), int(item["size"])
            if self._project_path_allowed(root, path, settings, phase="preprocess",
                                          size_bytes=size, path_policy=policy):
                items.append((root, path, size, int(item["mtime_ns"])))
        next_cursor = page.get("next_path")
        if page.get("has_more") and (not isinstance(next_cursor, str) or next_cursor <= cursor):
            raise RuntimeError("inventory page cursor did not advance")
        def checkpoint(con: Any) -> bool | None:
            if not _inventory_current(con, row, request_generation) or not con.execute(
                "SELECT 1 FROM inventory_page_state WHERE root=? AND policy=? AND request_generation=? "
                "AND owner=? AND pass=? AND cursor=? AND verified=?",
                (root, digest, request_generation, _INVENTORY_PROCESS, pass_number, cursor, verified),
            ).fetchone():
                return None
            if "oversized_file" in page.get("inventory_status", {}).get("reasons", ()):
                con.execute("UPDATE inventory_page_state SET size_gap=1 WHERE root=?", (root,))
            if pass_number == 1:
                con.executemany("INSERT INTO inventory_page_rows(root,path,size,mtime_ns) VALUES(?,?,?,?)", items)
            else:
                for _, path, size, mtime in items:
                    old = con.execute("SELECT size,mtime_ns FROM inventory_page_rows WHERE root=? AND path=?",
                                      (root, path)).fetchone()
                    if old is None or (old["size"], old["mtime_ns"]) != (size, mtime):
                        con.execute("DELETE FROM inventory_page_state WHERE root=?", (root,))
                        con.execute("DELETE FROM inventory_page_rows WHERE root=?", (root,))
                        return False
            count = verified + len(items) if pass_number == 2 else 0
            if page.get("has_more"):
                con.execute("UPDATE inventory_page_state SET cursor=?,verified=? WHERE root=?",
                            (next_cursor, count, root))
            elif pass_number == 1:
                con.execute("UPDATE inventory_page_state SET pass=2,cursor='',verified=0 WHERE root=?", (root,))
            else:
                total = con.execute("SELECT COUNT(*) FROM inventory_page_rows WHERE root=?", (root,)).fetchone()[0]
                if count != total:
                    con.execute("DELETE FROM inventory_page_state WHERE root=?", (root,))
                    con.execute("DELETE FROM inventory_page_rows WHERE root=?", (root,))
                    return False
                con.execute("UPDATE inventory_page_state SET pass=3,cursor='',verified=? WHERE root=?",
                            (count, root))
            return True
        # A verified checkpoint is durable. Re-read the final page after a crash;
        # publishing is a separate transaction and never trusts an unverified pass.
        ok = self._write_retry(checkpoint, actor_priority=0)
        if ok is None:
            return False
        if not ok:
            return True
        if pass_number == 2 and not page.get("has_more"):
            return self._publish_paged_inventory(row, settings, context, request_generation, recheck_pending, force)
        return True

    def _step_incremental_inventory(self, row: dict[str, Any], dirty_paths: set[str], *,
                                    _force_generation: int | None = None) -> bool:
        """Apply watcher-confirmed path changes without rescanning the repository."""
        from . import preprocess as services_module
        root = str(row["root"])
        base = services_module.Path(root)
        _, project_context = self._project_config_context(root)
        policy_digest = getattr(project_context, "config_digest", None)
        errors = getattr(getattr(project_context, "resolution", None), "error_codes", None)
        if (project_context is None or getattr(project_context, "settings", None) is None
                or str(getattr(project_context, "root", "")) != root
                or type(policy_digest) is not str or len(policy_digest) != 64
                or any(char not in "0123456789abcdef" for char in policy_digest)
                or type(errors) is not tuple or errors
                or not callable(getattr(project_context, "config_is_current", None))):
            return False
        settings = project_context.settings
        now = services_module.time.time()
        paths = sorted(set(str(x).replace("\\", "/") for x in dirty_paths if x))
        if not paths:
            return False
        path_policy = services_module.ProjectPathPolicy(root, settings)
        if any(services_module.Path(rel).name in {".local-ai.toml", ".local-ai.worktree.toml"} for rel in paths):
            # Policy changes can affect paths outside the dirty batch. Recompute full inventory.
            return False
        placeholders = ",".join("?" for _ in paths)
        with self._db_lock, services_module.closing(self._connect()) as con:
            current = con.execute(
                "SELECT registered_at,workspace,generation,phase,inventory_completed_generation FROM projects WHERE root=?",
                (root,),
            ).fetchone()
            snapshot = _inventory_snapshot(row, current) if current is not None else None
            if snapshot is None and (current is not None or "registered_at" in row):
                return False
            old_rows = con.execute(
                f"SELECT path,content_hash,size,mtime_ns,card_key,rag_hash,needs_hash FROM file_refs WHERE root=? AND path IN ({placeholders})",
                (root, *paths),
            ).fetchall()
            old_paths = {str(r["path"]) for r in old_rows}
            for rel in paths:
                if rel in old_paths:
                    continue
                # A directory event may refer to a removed or replaced subtree.
                # The root/path index makes this a bounded prefix lookup.
                directory = rel.rstrip("/")
                if con.execute(
                    "SELECT 1 FROM file_refs WHERE root=? AND path>=? AND path<? LIMIT 1",
                    (root, directory + "/", directory + "0"),
                ).fetchone() is not None:
                    return False
        old = {str(r["path"]): r for r in old_rows}

        manifest_names = {
            "package.json", "deno.json", "deno.jsonc", "pyproject.toml", "composer.json", "composer.lock", "package-lock.json", "pnpm-lock.yaml",
            "yarn.lock", "Cargo.toml", "Cargo.lock", "go.mod", "go.sum", "go.work", "pom.xml", "build.gradle", "build.gradle.kts",
            "requirements.txt", "Pipfile", "poetry.lock", "uv.lock", "Gemfile", "Gemfile.lock", "packages.lock.json", "global.json",
            "Directory.Build.props", "Directory.Build.targets", "Directory.Packages.props", "libs.versions.toml",
        }
        present: dict[str, tuple[int, int]] = {}
        deleted: set[str] = set()
        topology_changed = False
        for rel in paths:
            relative = services_module.Path(rel)
            if relative.is_absolute() or ".." in relative.parts:
                return False
            target = base / relative
            try:
                if self.repo_tools._inventory_path_has_link(base, target):
                    # A link can replace a previously indexed file. A full
                    # inventory removes its stale reference without following it.
                    return False
                info = target.lstat()
            except FileNotFoundError:
                if rel in old:
                    deleted.add(rel)
                    topology_changed = True
                continue
            except (OSError, ValueError):
                return False
            if stat.S_ISREG(info.st_mode):
                size, mtime_ns = int(info.st_size), int(info.st_mtime_ns)
                if size > int(getattr(self.repo_tools, "max_file_bytes", size)):
                    # An oversized path still exists. Reconcile the entire batch
                    # before any ref, source index or FTS deletion can be applied.
                    return False
                if not self._project_path_allowed(
                    root, rel, settings, phase="preprocess", size_bytes=size,
                    path_policy=path_policy,
                ):
                    if rel in old:
                        deleted.add(rel)
                        topology_changed = True
                    continue
                present[rel] = (size, mtime_ns)
                topology_changed = topology_changed or rel not in old
            elif stat.S_ISDIR(info.st_mode):
                # New or moved directories may contain files absent from this batch.
                return False
            elif rel in old:
                deleted.add(rel)
                topology_changed = True

        if any(rel not in old for rel in present):
            limit = max(0, int(self.repo_tools.max_files))
            with self._db_lock, services_module.closing(self._connect()) as con:
                count = int(con.execute(
                    "SELECT COUNT(1) FROM (SELECT 1 FROM file_refs WHERE root=? LIMIT ?)",
                    (root, limit + 1),
                ).fetchone()[0])
            additions = sum(rel not in old for rel in present)
            if count > limit or count + additions - len(deleted) > limit:
                # Full inventory decides completeness under the configured bound.
                return False

        if not present and not deleted:
            # Editors can emit transient create/delete events before the file is visible.
            # Keep the full periodic inventory as the fallback instead of spinning.
            return False

        # A watcher event is only a candidate change. Mutagen and some editors can
        # rewrite timestamps/metadata while preserving bytes, so verify content for
        # the coalesced batch before invalidating indexes or bumping generation.
        # Hash only those paths; building a full Git snapshot defeats incremental work.
        def _content_identity(rel: str) -> tuple[str, bool]:
            try:
                path = services_module.Path(root) / rel
                invalidate = getattr(self.repo_tools, "invalidate_snapshot", None)
                if callable(invalidate):
                    invalidate(path)
                digest = str(self.repo_tools._hash_file_only(path) or "")
            except Exception:
                digest = ""
            return digest, bool(digest)

        content_hashes: dict[str, str] = {}
        hash_ok: set[str] = set()
        for rel in sorted(present):
            digest, ok = _content_identity(rel)
            if ok:
                content_hashes[rel] = digest
                hash_ok.add(rel)

        content_changed = set(deleted)
        for rel in present:
            existing = old.get(rel)
            old_hash = str(existing["content_hash"] or "") if existing else ""
            if (existing is None or bool(existing["needs_hash"])
                    or rel not in hash_ok or content_hashes[rel] != old_hash):
                content_changed.add(rel)

        manifest_changed = any(services_module.Path(path).name in manifest_names for path in content_changed)
        changed_count = len(content_changed)
        major = topology_changed or manifest_changed or changed_count >= int(self.cfg.get("major_change_files", 60))
        ratio_min_files = max(2, int(self.cfg.get("major_change_ratio_min_files", 12)))
        if changed_count >= ratio_min_files and not topology_changed and not major:
            # The old rows above cover only the dirty batch. Use the whole
            # project as the denominator, matching the full inventory path.
            with self._db_lock, services_module.closing(self._connect()) as con:
                total_files = con.execute("SELECT COUNT(*) FROM file_refs WHERE root=?", (root,)).fetchone()[0]
            changed_ratio = changed_count / max(1, total_files)
            major = changed_ratio >= float(self.cfg.get("major_change_ratio", 0.15))
        generation = int(row.get("generation", 0)) + (1 if major else 0)

        def _apply(con: services_module.sqlite3.Connection) -> bool:
            if snapshot is not None:
                if not _inventory_current(con, snapshot):
                    return False
            elif con.execute("SELECT 1 FROM projects WHERE root=?", (root,)).fetchone():
                # Direct maintenance of detached refs cannot cross a registration.
                return False
            for rel in deleted:
                con.execute("DELETE FROM file_refs WHERE root=? AND path=?", (root, rel))
                con.execute("DELETE FROM source_index WHERE root=? AND path=?", (root, rel))
                self._delete_fts_rows(con, "root=? AND path=?", (root, rel))
            delete_removed_business_paths(con, root, deleted)
            for rel in content_changed.difference(deleted):
                con.execute("DELETE FROM source_index WHERE root=? AND path=?", (root, rel))
                self._delete_fts_rows(con, "root=? AND path=?", (root, rel))
            for rel, (size, mtime_ns) in present.items():
                existing = old.get(rel)
                old_hash = str(existing["content_hash"] or "") if existing else ""
                old_rag_hash = str(existing["rag_hash"] or "") if existing else ""
                old_card = existing["card_key"] if existing else None
                digest = content_hashes.get(rel)
                content_same = bool(existing is not None and digest and digest == old_hash)
                stored_hash = digest or old_hash
                needs_hash = int(not digest)
                stored_card = old_card if content_same else None
                stored_rag_hash = old_rag_hash if content_same else None
                con.execute(
                    """INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,rag_hash,generation,card_key,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(root,path) DO UPDATE SET
                       content_hash=excluded.content_hash,size=excluded.size,mtime_ns=excluded.mtime_ns,
                       needs_hash=excluded.needs_hash,rag_hash=excluded.rag_hash,generation=excluded.generation,
                       card_key=excluded.card_key,updated_at=excluded.updated_at""",
                    (root, rel, stored_hash, size, mtime_ns, needs_hash, stored_rag_hash, generation, stored_card, now),
                )
            delete_superseded_business_pages(con, root, {
                rel: content_hashes[rel] for rel in present
                if rel in old and old[rel]["content_hash"] and rel in hash_ok
                and content_hashes[rel] != old[rel]["content_hash"]
            })
            # Keep project-wide derived caches intact. Per-path source rows above
            # are invalidated precisely; a broad change must never clear every
            # module/project cache in one operation.
            return True

        # A policy change can affect files outside this dirty batch. Defer
        # to full inventory rather than publishing under the old policy.
        if project_context.config_is_current() is not True:
            return False
        if not self._write_retry(_apply):
            return False
        if snapshot is None:
            return True

        structural_hash = row.get("structural_hash")
        if topology_changed:
            with self._db_lock, services_module.closing(self._connect()) as con:
                all_paths = [str(r[0]) for r in con.execute("SELECT path FROM file_refs WHERE root=? ORDER BY path", (root,)).fetchall()]
            structural_hash = services_module.stable_hash({
                "structure": [(path, services_module.Path(path).suffix.lower()) for path in all_paths],
                "models": {k: self.config.get("models", {}).get(k) for k in ("fast_code", "heavy_code", "reasoning")},
                "analyzer": services_module.PREPROCESS_ANALYZER_VERSION,
                "project_config": policy_digest,
                "project_type": getattr(settings, "project_type", None),
                "solution_path": getattr(settings, "solution_path", None),
                "language_overrides": getattr(settings, "language_overrides", {}),
            })
        inventory_hash = services_module.stable_hash({"previous": row.get("inventory_hash"), "dirty": sorted(content_changed)})
        if not content_changed:
            with self._db_lock, services_module.closing(self._connect()) as con:
                project_card = con.execute("SELECT 1 FROM project_cards WHERE root=?", (root,)).fetchone()
            if project_card is None:
                # Metadata-only events must not conceal a missing derived card
                # after a partial restore.
                return self._set_project(root, phase="project", status="queued", force_refresh=0,
                                         _force_generation=_force_generation, _expected_snapshot=snapshot)
            interval = max(30, int(self.cfg.get("auto_recheck_seconds", 1800)))
            if not self._set_project(
                root, phase="complete", status="complete", force_refresh=0,
                next_check_at=now + interval, last_error=None, retry_after=0,
                inventory_hash=row.get("inventory_hash"), structural_hash=structural_hash,
                stats_json=services_module.json_dumps({
                    "changed_files": 0, "changed_paths": [], "major_change": False,
                    "incremental_watcher": True, "ignored_metadata_events": len(paths),
                }),
                _force_generation=_force_generation, _expected_snapshot=snapshot,
            ):
                return False
            with self._stats_lock:
                self._stats["watcher_noop_events"] = self._stats.get("watcher_noop_events", 0) + len(paths)
                self._stats["watcher_incremental_runs"] = self._stats.get("watcher_incremental_runs", 0) + 1
                self._stats["watcher_incremental_files"] = self._stats.get("watcher_incremental_files", 0) + len(paths)
            return True
        if not self._set_project(
            root, phase="hash", status="running", generation=generation, force_refresh=0,
            inventory_hash=inventory_hash, structural_hash=structural_hash,
            last_error=None, retry_after=0,
            stats_json=services_module.json_dumps({
                "changed_files": len(content_changed), "changed_paths": sorted(content_changed)[:256], "major_change": major,
                "incremental_watcher": True,
            }),
            _force_generation=_force_generation, _expected_snapshot=snapshot,
        ):
            return False
        if major:
            with self._stats_lock:
                self._stats["major_invalidations"] += 1
        with self._stats_lock:
            self._stats["watcher_incremental_runs"] = self._stats.get("watcher_incremental_runs", 0) + 1
            self._stats["watcher_incremental_files"] = self._stats.get("watcher_incremental_files", 0) + len(content_changed)
        return True

    def _linked_worktree_parent(self, root: str) -> str | None:
        from . import preprocess as services_module
        root_path = services_module.Path(root)
        if not (root_path / ".git").is_file():
            return None
        try:
            from .project_config import _git_common_dir, _git_primary_worktree_root
            common_dir = _git_common_dir(root_path)
            primary = _git_primary_worktree_root(root_path, common_dir)
            return str(primary) if primary is not None else ""
        except (OSError, RuntimeError, ValueError):
            return ""

    def _wait_for_parent_preprocessing(self, root: str) -> bool:
        from . import preprocess as services_module
        parent_root = self._linked_worktree_parent(root)
        if parent_root is None:
            return False
        if not parent_root or not self._parent_snapshot_is_current(parent_root):
            now = services_module.time.time()
            child = self._project_row(root)
            registered_at = float(child["registered_at"] or 0) if child is not None else 0
            # Parent reuse is an optimization. A blocked or unregistered parent
            # must never prevent a worktree from indexing its own files.
            if not registered_at or now - registered_at >= 30:
                return False
            self._set_project(
                root, status="queued", phase="inventory", next_check_at=registered_at + 30,
                retry_after=registered_at + 30, last_error=None,
            )
            return True
        self._seed_from_parent(root, parent_root)
        return False

    def _step_inventory(self, row: dict[str, Any]) -> bool:
        consumed: set[str] = set()
        completed = False
        try:
            completed = self._step_inventory_with_paths(row, consumed)
            return completed
        finally:
            # A failed or interrupted scan cannot acknowledge consumed watcher
            # events. Require content reconciliation before trusting coverage.
            if consumed and not completed:
                self._defer_watch_reconciliation(str(row["root"]), content_recheck=True)

    def _step_inventory_with_paths(self, row: dict[str, Any], consumed: set[str]) -> bool:
        from . import preprocess as services_module
        from .preprocess_status import _metadata_only_worktree_alias

        root = str(row["root"])
        if self._defer_missing_project_root(root):
            return False
        with self._db_lock, services_module.closing(self._connect()) as con:
            request_state = con.execute(
                "SELECT registered_at,workspace,generation,phase,inventory_request_generation,inventory_completed_generation,"
                "inventory_content_recheck_generation,force_refresh,stats_json FROM projects WHERE root=?", (root,),
            ).fetchone()
        if request_state is None:
            return False
        snapshot = _inventory_snapshot(row, request_state)
        if snapshot is None:
            return False
        row = snapshot
        request_generation = int(request_state["inventory_request_generation"] or 0)
        completed_generation = int(request_state["inventory_completed_generation"] or 0)
        durable_request_pending = request_generation > completed_generation
        with self._dirty_lock:
            request_pending = durable_request_pending or bool(self._pending_inventory_requests.get(root, 0))
        recheck_generation = int(request_state["inventory_content_recheck_generation"] or 0)
        recheck_pending = durable_request_pending and recheck_generation > completed_generation
        force = bool(request_state["force_refresh"])
        metadata_only = _metadata_only_worktree_alias(root)
        if metadata_only is not False:
            # A Serena-only worktree folder has no checkout to index. Retain its
            # registration and existing data, and retry after the checkout returns.
            retry_at = services_module.time.time() + 300
            self._set_project(root, status="queued", phase="inventory", retry_after=retry_at,
                              next_check_at=retry_at, last_error=None)
            # A successful step clears retry_after in _mark_step_recovered.
            return False
        if self._wait_for_parent_preprocessing(root):
            return True
        def defer_policy(reason: str, delay: float) -> bool:
            # Keep a full inventory pending: a subsequent watcher batch must not
            # reconcile just a few paths after the project-wide policy changed.
            if not request_pending:
                self.request_project_inventory(root)
            retry_at = services_module.time.time() + delay
            self._set_project(root, status="queued", phase="inventory", retry_after=retry_at,
                              next_check_at=retry_at, last_error=reason)
            return False

        def policy_invalid(context: Any) -> bool:
            digest = getattr(context, "config_digest", None)
            errors = getattr(getattr(context, "resolution", None), "error_codes", None)
            return (getattr(context, "settings", None) is None
                    or str(getattr(context, "root", "")) != root
                    or type(digest) is not str or len(digest) != 64
                    or any(char not in "0123456789abcdef" for char in digest)
                    or type(errors) is not tuple or bool(errors)
                    or not callable(getattr(context, "config_is_current", None)))

        policy_api, project_context = self._project_config_context(root)
        if project_context is None or policy_invalid(project_context):
            return defer_policy("project_policy_unavailable", 30.0)
        settings = project_context.settings
        config_digest = project_context.config_digest
        dirty_paths = self._consume_dirty_paths(root)
        consumed.update(dirty_paths)
        paged_active = self._paged_inventory_active(root)
        previous_gap = (code_index_progress_stats(request_state or row).get("inventory_size_gap")
                        or row.get("last_error") == "inventory_incomplete:oversized_file")
        if (not previous_gap and not request_pending and dirty_paths and row.get("last_complete_at") and not force
                and not self._pending_stub_cards(root) and not paged_active):
            if self._step_incremental_inventory(row, dirty_paths, _force_generation=request_generation):
                return True
            # Unsupported path batches need a full scan. An obsolete worker
            # must leave that scan to the replacement or newer request.
            with self._db_lock, services_module.closing(self._connect()) as con:
                if not _inventory_current(con, row, request_generation):
                    return False
        if paged_active:
            return self._step_paged_inventory(row, settings=settings, context=project_context,
                request_generation=request_generation, dirty_paths=dirty_paths, recheck_pending=recheck_pending, force=force)
        # Metadata-only inventory: do not read/hash every file in one uninterruptible
        # pass. Content hashes are filled by the next checkpointed phase.
        inventory = self.repo_tools.file_inventory(root, include_hashes=False)
        if not inventory.get("success"):
            if self._defer_missing_project_root(root):
                return False
            raise RuntimeError(str(inventory.get("error", "inventory failed")))
        # Size exclusions skip individual files. Any other limit may have
        # interrupted enumeration, so never use such a listing for indexing.
        size_gap = (inventory.get("complete") is False
                    and inventory.get("inventory_status", {}).get("reasons") == ["oversized_file"])
        if inventory.get("complete") is not True and not size_gap:
            reason_set = set(inventory.get("inventory_status", {}).get("reasons", ()))
            if "file_limit" in reason_set and not (reason_set - {"file_limit", "oversized_file"}):
                return self._step_paged_inventory(row, settings=settings, context=project_context,
                    request_generation=request_generation, dirty_paths=dirty_paths, recheck_pending=recheck_pending, force=force)
            reasons = ",".join(str(reason) for reason in inventory.get("inventory_status", {}).get("reasons", []))
            # Repeating the same bounded scan cannot resolve stable completeness
            # failures such as oversized_file. Park this project until an
            # explicit inventory request signals a possible source or limit change.
            failures = inventory.get("inventory_status", {}).get("failure_counts", {})
            safe_kinds = ("permission_denied", "file_missing", "io_error", "unexpected_error")
            details = ",".join(
                f"{kind}:{failures[kind]}" for kind in safe_kinds
                if isinstance(failures, dict) and type(failures.get(kind)) is int and failures[kind] > 0
            )
            last_error = "inventory_incomplete:" + (reasons or "unknown")
            if details:
                last_error += ";failures=" + details
            # A disappearing file or a stat failure may clear on its own. Allow
            # one delayed full scan. Rebalancing clears retry_after on dispatch,
            # but preserves next_check_at until a fresh request resets it.
            retry_at = 0.0
            if (reasons == "inventory_error" and isinstance(failures, dict)
                    and set(failures) <= {"file_missing", "io_error"}):
                if (str(row.get("last_error") or "").startswith("inventory_incomplete:inventory_error")
                        and row.get("next_check_at")):
                    last_error += ";retry_exhausted"
                else:
                    retry_at = services_module.time.time() + 30.0
            self._set_project(root, status="waiting", phase="inventory", retry_after=retry_at,
                              next_check_at=retry_at, last_error=last_error,
                              _expected_snapshot=row, _expected_inventory_generation=request_generation)
            return False
        if self._yield():
            return False
        _, current_context = self._project_config_context(root)
        if current_context is None or policy_invalid(current_context):
            return defer_policy("project_policy_unavailable", 30.0)
        if config_digest != current_context.config_digest:
            return defer_policy("project_policy_changed_during_inventory", 1.0)
        inventory_files = {str(item["path"]): item for item in inventory.get("files", []) if item.get("path")}
        self._add_project_text_extensions(root, inventory_files, policy_api, project_context)
        new_files: dict[str, dict[str, services_module.Any]] = {}
        # Use the same immutable settings and canonical root throughout this
        # batch; each candidate still resolves and checks its own path.
        path_policy = services_module.ProjectPathPolicy(root, settings) if inventory_files else None
        for item in inventory_files.values():
            relative = str(item.get("path") or "")
            if not relative:
                continue
            try:
                size = int(item.get("size", 0))
            except (TypeError, ValueError, OverflowError):
                continue
            if self._project_path_allowed(
                root, relative, settings, phase="preprocess", size_bytes=size,
                path_policy=path_policy,
            ):
                new_files[relative] = item
        new_files.update(self._forced_preprocess_files(root, settings))
        with self._db_lock, services_module.closing(self._connect()) as con:
            old_rows = con.execute(
                "SELECT path,content_hash,size,mtime_ns,card_key,rag_hash,needs_hash FROM file_refs WHERE root=?", (root,)
            ).fetchall()
            old = {r["path"]: r for r in old_rows}
        changed = {
            path for path, item in new_files.items()
            if path not in old or int(old[path]["size"] or 0) != int(item.get("size", 0))
            or int(old[path]["mtime_ns"] or 0) != int(item.get("mtime_ns", 0))
        }
        # A concurrent ordinary inventory request can force a full scan even
        # when watcher paths are present. Their content may have changed with
        # identical size and timestamp, so carry those paths into hashing.
        changed.update(dirty_paths)
        deleted = set(old) - set(new_files)
        if size_gap and (deleted or not new_files or any(
            int(item["size"]) > self.repo_tools.max_file_bytes for item in new_files.values()
        )):
            # An omitted reference may still exist. Never infer a deletion
            # from an incomplete listing or ingest a forced oversized entry.
            self._park_oversized_inventory(row, request_generation)
            return False
        changed.update(deleted)
        changed_ratio = len(changed) / max(1, max(len(old), len(new_files)))
        # Timestamp-only changes still need a content hash, but are not evidence
        # of a broad content change. Keep them out of the project-wide invalidation
        # threshold; _step_hash decides whether each candidate's content changed.
        major_changed = {
            path for path, item in new_files.items()
            if path not in old
            or int(old[path]["size"] or 0) != int(item.get("size", 0))
        }
        major_changed.update(deleted)
        major_changed_ratio = len(major_changed) / max(1, max(len(old), len(new_files)))
        manifest_names = {
            "package.json", "deno.json", "deno.jsonc", "pyproject.toml", "composer.json", "composer.lock", "package-lock.json", "pnpm-lock.yaml",
            "yarn.lock", "Cargo.toml", "Cargo.lock", "go.mod", "go.sum", "go.work", "pom.xml", "build.gradle", "build.gradle.kts",
            "requirements.txt", "Pipfile", "poetry.lock", "uv.lock", "Gemfile", "Gemfile.lock", "packages.lock.json", "global.json",
            "Directory.Build.props", "Directory.Build.targets", "Directory.Packages.props", "libs.versions.toml",
        }
        manifest_changed = any(services_module.Path(path).name in manifest_names for path in major_changed)
        # Structural identity is intentionally deterministic/cheap and independent
        # of local LLM output. Content-sensitive manifests are re-hashed next.
        structure = [(p, services_module.Path(p).suffix.lower()) for p, x in sorted(new_files.items())]
        structural_hash = services_module.stable_hash({
            "structure": structure,
            "models": {k: self.config.get("models", {}).get(k) for k in ("fast_code", "heavy_code", "reasoning")},
            "analyzer": services_module.PREPROCESS_ANALYZER_VERSION,
            "project_config": config_digest,
            "project_type": getattr(settings, "project_type", None),
            "solution_path": getattr(settings, "solution_path", None),
            "language_overrides": getattr(settings, "language_overrides", {}),
        })
        # Filtering and structural identity can take time on a large project.
        # Reuse the already resolved context's signatures before publishing any
        # file refs or completed inventory under this policy.
        if current_context.config_is_current() is not True:
            return defer_policy("project_policy_changed_during_inventory", 1.0)
        now = services_module.time.time()
        if (
            not changed and not size_gap and not previous_gap
            and not force and not request_pending
            and row.get("last_complete_at")
            and row.get("structural_hash") == structural_hash
        ):
            rag_allowed = self._project_phase_allowed(root, "rag")
            with self._db_lock, services_module.closing(self._connect()) as con:
                uncarded = con.execute("SELECT COUNT(*) FROM file_refs WHERE root=? AND card_key IS NULL", (root,)).fetchone()[0]
                project_card = con.execute("SELECT card_json FROM project_cards WHERE root=?", (root,)).fetchone()
                unragged = (
                    con.execute("SELECT COUNT(*) FROM file_refs WHERE root=? AND (rag_hash IS NULL OR rag_hash<>content_hash)", (root,)).fetchone()[0]
                    if rag_allowed
                    else 0
                )
            pending_stubs = self._pending_stub_cards(root)
            if uncarded == 0 and unragged == 0 and pending_stubs == 0:
                def publish(**values: Any) -> bool:
                    # An inventory checkpoint must not consume a later scan request
                    # or overwrite a registration that replaced the scanned root.
                    return self._set_project(
                        root, force_refresh=0, _force_generation=request_generation,
                        _expected_inventory_generation=request_generation,
                        _expected_snapshot=row, **values,
                    )

                # A completed registry row can outlive its derived project card
                # after a partial restore or index repair. Rebuild that card
                # before declaring the unchanged inventory complete.
                if project_card is None:
                    return publish(phase="project", status="queued")
                from .preprocess_cards import BUSINESS_SOURCE_SCAN_VERSION, PROJECT_PROMPT_VERSION
                synthesis_pending = False
                source_scan_changed = False
                if project_card:
                    try:
                        project_data = services_module.json.loads(project_card["card_json"])
                        version = project_data.get("project_prompt_version")
                        synthesis_pending = project_data.get("synthesis_pending") is True
                        scan = project_data.get("business_source_scan")
                        source_scan_changed = (not isinstance(scan, dict)
                                               or scan.get("version") != BUSINESS_SOURCE_SCAN_VERSION
                                               or scan.get("status") == "authorization_unavailable")
                    except (ValueError, TypeError, AttributeError):
                        version = None
                        synthesis_pending = False
                    if source_scan_changed:
                        from .repo_knowledge_discovery import source_business_scan_enabled

                        source_scan_changed = source_business_scan_enabled(self.config, root)
                    if version != PROJECT_PROMPT_VERSION or source_scan_changed or (synthesis_pending and not self._gpu_yield()):
                        return publish(phase="project", status="queued")
                # Matching source hashes can still have vectors in the old embedding space.
                if rag_allowed and self._rag_reindex_paths(root, str(row["workspace"]), limit=1):
                    return publish(phase="rag")
                if rag_allowed:
                    # The RAG store may have been restored independently of
                    # file_refs. Continue the bounded audit in the RAG phase
                    # before declaring an unchanged inventory complete.
                    _, current_registration = self._begin_rag_audit(row)
                    audit_more = self._audit_rag_sync_batch(
                        root, str(row["workspace"]), current_registration=current_registration,
                    )
                    with self._db_lock, services_module.closing(self._connect()) as con:
                        missing_rag = con.execute(
                            "SELECT 1 FROM file_refs WHERE root=? AND needs_hash=0 "
                            "AND content_hash<>'' AND COALESCE(rag_hash,'')<>content_hash LIMIT 1",
                            (root,),
                        ).fetchone()
                    if audit_more or missing_rag is not None:
                        return publish(phase="rag", status="queued")
                recheck = float(self.cfg.get("auto_recheck_seconds", 1800))
                if synthesis_pending:
                    recheck = min(recheck, 30.0)
                return publish(phase="complete", status="complete", next_check_at=now + recheck, updated_at=now)

        ratio_min_files = max(2, int(self.cfg.get("major_change_ratio_min_files", 12)))
        major = force or row.get("structural_hash") not in {None, structural_hash} or manifest_changed \
            or len(major_changed) >= int(self.cfg.get("major_change_files", 60)) \
            or (len(major_changed) >= ratio_min_files and major_changed_ratio >= float(self.cfg.get("major_change_ratio", 0.15)))
        generation = int(row.get("generation", 0)) + (1 if major else 0)
        inventory_hash = services_module.stable_hash([(p, int(x.get("size", 0)), int(x.get("mtime_ns", 0))) for p, x in sorted(new_files.items())])
        stats_json = services_module.json_dumps({
            "changed_files": len(changed), "changed_paths": sorted(changed)[:256],
            "changed_ratio": round(changed_ratio, 4), "major_change": major,
            "incremental_watcher": False,
            "inventory_content_recheck": recheck_pending,
            **({"inventory_size_gap": True} if size_gap else {}),
        })
        updated_at = services_module.time.time()

        with self._db_lock, services_module.closing(self._connect()) as con:
            con.execute("BEGIN IMMEDIATE")
            if not _inventory_current(con, row):
                return False
            for path in deleted:
                con.execute("DELETE FROM file_refs WHERE root=? AND path=?", (root, path))
                con.execute("DELETE FROM source_index WHERE root=? AND path=?", (root, path))
                self._delete_fts_rows(con, "root=? AND path=?", (root, path))
            delete_removed_business_paths(con, root, deleted)
            for path, item in new_files.items():
                existing = old.get(path)
                # Inventory requests require a fresh scan, not a full content
                # rehash. Preserve unfinished hashes across interrupted scans.
                stat_changed = force or recheck_pending or path in changed or bool(existing and existing["needs_hash"])
                old_hash = str(existing["content_hash"] or "") if existing else ""
                old_rag_hash = str(existing["rag_hash"] or "") if existing else ""
                old_card = existing["card_key"] if existing else None
                # Lexical indexing reads working-tree bytes and uses SHA-256.
                # Git blob IDs use a different hash domain (and may apply clean
                # filters), so they cannot serve as content identities here.
                seeded_hash = old_hash
                needs_hash = int(stat_changed or not old_hash or old_hash.startswith("git:"))
                con.execute(
                    """INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,rag_hash,generation,card_key,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(root,path) DO UPDATE SET
                       content_hash=excluded.content_hash,size=excluded.size,mtime_ns=excluded.mtime_ns,
                       needs_hash=excluded.needs_hash,rag_hash=excluded.rag_hash,generation=excluded.generation,
                       card_key=excluded.card_key,updated_at=excluded.updated_at""",
                    (
                        root, path, seeded_hash, int(item.get("size", 0)), int(item.get("mtime_ns", 0)), needs_hash,
                        old_rag_hash, generation, old_card, now,
                    ),
                )
            # Keep project-wide derived caches intact. Per-path content changes
            # are handled by the hash/index phases; never clear every project
            # cache because an inventory crosses the major-change threshold.
            con.execute(
                """UPDATE projects SET phase='hash',status=CASE WHEN paused=1 THEN status ELSE 'running' END,generation=?,
                       force_refresh=CASE WHEN inventory_request_generation>? THEN force_refresh ELSE ? END,
                       inventory_completed_generation=MAX(inventory_completed_generation,?),
                       inventory_hash=?,structural_hash=?,last_error=NULL,retry_after=0,
                       stats_json=?,updated_at=? WHERE root=?""",
                (
                    generation, request_generation, int(force),
                    request_generation, inventory_hash, structural_hash, stats_json, updated_at, root,
                ),
            )
            con.commit()
        self._link_content_reuse(root)
        if major:
            with self._stats_lock:
                self._stats["major_invalidations"] += 1
        self._invalidate_status_cache()
        return True

