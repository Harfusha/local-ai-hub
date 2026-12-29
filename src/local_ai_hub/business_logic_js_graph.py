"""Resolve explicit relative ES module function calls from verified source files."""
from __future__ import annotations

import hashlib
import json
import posixpath
import time
from functools import lru_cache
from typing import Any

from .business_graph_sources import graph_source_error
from .evidence import _evidence_path_under_root
from .preprocess_card_store import path_file_card_identity_matches
from .repo_knowledge_discovery import _is_test_code_path
from .repo_knowledge_privacy import contains_private_project_data
from .repo_task_handoff import _safe_relative_path
from .treesitter_parser import parse_module_links_batch

_LANGUAGES = {".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
              ".ts": "typescript", ".mts": "typescript", ".cts": "typescript", ".tsx": "tsx"}


def project_js_graph(con: Any, root: str, *, deadline: float) -> dict[str, Any]:
    """Return source-cited direct calls; never resolve packages or dynamic dispatch."""
    def unavailable(status: str) -> dict[str, Any]:
        return {"status": status, "relationships": [], "evidence": []}

    if con.execute("SELECT 1 FROM projects WHERE root=?", (root,)).fetchone() is None:
        return unavailable("project_unavailable")
    clauses = " OR ".join("lower(f.path) LIKE ?" for _ in _LANGUAGES)
    rows = con.execute(
        f"""SELECT f.path,f.content_hash,f.card_key,c.model FROM file_refs f
            LEFT JOIN content_cards c ON c.card_key=f.card_key
            WHERE f.root=? AND ({clauses}) ORDER BY f.path LIMIT 4097""",
        (root, *("%" + ext for ext in _LANGUAGES)),
    ).fetchall()
    if len(rows) > 4096:
        return unavailable("scan_limit")
    files: dict[str, tuple[list[str], str, dict[str, Any]]] = {}
    paths: set[str] = set()
    stamps, revision_rows, pending = [], [], []
    total_bytes = unparsed = parser_failed = 0
    for row in rows:
        if time.monotonic() >= deadline - 0.1:
            return unavailable("scan_limit")
        path, digest = str(row["path"]), str(row["content_hash"])
        if not _safe_relative_path(path) or _is_test_code_path(path) or path.startswith(".local-ai-hub/"):
            continue
        if not path_file_card_identity_matches(str(row["card_key"] or ""), digest,
                                               str(row["model"] or ""), root, path):
            return unavailable("source_unavailable")
        source = _evidence_path_under_root(root, path, strict=True)
        if source is None:
            return unavailable("source_unavailable")
        try:
            stat = source.stat()
            total_bytes += stat.st_size
            if stat.st_size > 256 * 1024 or total_bytes > 64 * 1024 * 1024:
                return unavailable("scan_limit")
            with source.open("rb") as stream:
                raw = stream.read(256 * 1024 + 1)
            if len(raw) != stat.st_size or hashlib.sha256(raw).hexdigest() != digest:
                return unavailable("source_unavailable")
            text = raw.decode("utf-8-sig")
        except (OSError, UnicodeError):
            return unavailable("source_unavailable")
        ext = posixpath.splitext(path.lower())[1]
        pending.append((path, text, digest, _LANGUAGES[ext]))
        paths.add(path)
        stamps.append((path, source, stat, digest))
        revision_rows.append((path, digest))

    remaining = deadline - time.monotonic()
    if remaining < 0.1:
        return unavailable("scan_limit")
    batch = parse_module_links_batch([(text, language) for _, text, _, language in pending], timeout=remaining)
    if batch["status"] != "ok":
        return unavailable(batch["status"])
    if len(batch["results"]) != len(pending):
        return unavailable("parser_unavailable")
    for (path, text, digest, _), parsed in zip(pending, batch["results"]):
        if parsed.get("status") == "unavailable":
            unparsed += 1
            parser_failed += 1
        elif parsed.get("status") == "syntax_error":
            unparsed += 1
        elif parsed.get("status") != "ok" or not isinstance(parsed.get("module_links"), dict):
            return unavailable("parser_unavailable")
        else:
            files[path] = (text.splitlines(), digest, parsed["module_links"])

    def resolve(path: str, module: str) -> str | None:
        if not module.startswith(("./", "../")) or "\\" in module or "?" in module or "#" in module:
            return None
        base = posixpath.normpath(posixpath.join(posixpath.dirname(path), module))
        if base == ".." or base.startswith(("../", "/")):
            return None
        ext = posixpath.splitext(base)[1].lower()
        substitutions = {".js": (".js", ".ts", ".tsx"), ".jsx": (".jsx", ".tsx"),
                         ".mjs": (".mjs", ".mts"), ".cjs": (".cjs", ".cts")}
        # normpath removes directory markers. Such imports can only name an index.
        if module.rsplit("/", 1)[-1] in {"", ".", ".."}:
            directory = "" if base == "." else base
            candidates = [posixpath.join(directory, "index" + suffix) for suffix in _LANGUAGES]
        elif ext in _LANGUAGES:
            stem = base[:-len(ext)]
            candidates = [stem + suffix for suffix in substitutions.get(ext, (ext,))]
        else:
            candidates = [base + suffix for suffix in _LANGUAGES]
            candidates.extend(posixpath.join(base, "index" + suffix) for suffix in _LANGUAGES)
        found = [candidate for candidate in candidates if candidate in paths]
        return found[0] if len(found) == 1 and found[0] != path else None

    exports_by_path = {}
    reexports_by_path = {}
    for path, (_, _, module) in files.items():
        exports: dict[str, list[dict[str, Any]]] = {}
        reexports: dict[str, list[dict[str, Any]]] = {}
        for item in module["exports"]:
            exports.setdefault(item["name"], []).append(item)
        for item in module.get("reexports", []):
            reexports.setdefault(item["name"], []).append(item)
        exports_by_path[path], reexports_by_path[path] = exports, reexports

    @lru_cache(maxsize=16384)
    def resolve_export(
        path: str, symbol: str,
    ) -> tuple[str, dict[str, Any], tuple[tuple[str, int, int], ...]] | None:
        links: list[tuple[str, int, int]] = []
        visited: set[tuple[str, str]] = set()
        for _ in range(4):
            if path not in files or (path, symbol) in visited:
                return None
            visited.add((path, symbol))
            direct = exports_by_path[path].get(symbol, [])
            head, separator, tail = symbol.partition(".")
            indirect = reexports_by_path[path].get(head, [])
            if len(direct) + len(indirect) != 1:
                return None
            if direct:
                return path, direct[0], tuple(links)
            entry = indirect[0]
            target = resolve(path, entry["module"])
            if target is None:
                return None
            links.append((path, entry["line"], entry["end_line"]))
            path, symbol = target, entry["target"] + (separator + tail if separator else "")
        return None

    evidence, relationships = [], []
    refs: dict[tuple[str, int, int], str] = {}

    def reference(path: str, start: int, end: int | None = None) -> str | None:
        end = end or start
        key = (path, start, end)
        if key in refs:
            return refs[key]
        lines, digest, _ = files[path]
        if not 0 < start <= end <= len(lines) or end - start > 7:
            return None
        quote = "\n".join(lines[start - 1:end])
        if not quote.strip() or len(quote) > 2048 or contains_private_project_data([path, quote]):
            return None
        ident = f"JS{len(refs) + 1}"
        refs[key] = ident
        evidence.append({"id": ident, "source": {"path": path, "start_line": start, "end_line": end,
                         "content_digest": digest, "quote": quote}})
        return ident

    for path, (_, _, module) in files.items():
        if time.monotonic() >= deadline:
            return unavailable("scan_limit")
        imports = {item["local"]: item for item in module["imports"]}
        for caller in module["callers"]:
            for call in caller["calls"]:
                imported = imports.get(call["local"])
                if imported is None:
                    continue
                target = resolve(path, imported["module"])
                if target is None or target not in files:
                    continue
                symbol = (f"{imported['name']}.{call['member']}" if imported["name"] and call["member"]
                          else imported["name"] or call["member"])
                resolved = resolve_export(target, symbol)
                if resolved is None:
                    continue
                target, exported, export_links = resolved
                if target == path:
                    continue
                ids = [reference(path, caller["line"]), reference(path, imported["line"], imported["end_line"]),
                       reference(path, call["line"], call["end_line"]), reference(target, exported["line"])]
                ids.extend(reference(link_path, start, end) for link_path, start, end in export_links)
                if "export_line" in exported:
                    ids.append(reference(target, exported["export_line"]))
                if not all(ids):
                    continue
                relationships.append({"source_entity": f"{path}:{caller['name']}",
                    "target_entity": f"{target}:{exported['name']}",
                    "statement": f"{caller['name']} directly calls imported {symbol}.",
                    "evidence_ids": list(dict.fromkeys(ids)), "source_candidate": True})
                if len(relationships) > 8192:
                    return unavailable("scan_limit")
    # Parsing can span an in-place edit with unchanged size and restored mtime.
    source_error = graph_source_error(root, stamps, deadline)
    if source_error:
        return unavailable(source_error)
    revision = hashlib.sha256(json.dumps(["js-graph-v3", revision_rows], separators=(",", ":")).encode()).hexdigest()
    return {"status": "available", "revision": revision, "scanned_files": len(paths), "unparsed_files": unparsed,
            "parser_failed_files": parser_failed,
            "relationships": relationships, "evidence": evidence}
