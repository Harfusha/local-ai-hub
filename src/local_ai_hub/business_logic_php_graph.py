"""Cite explicitly named PHP static references in complete, verified indexed source."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import time
from typing import Any

from .evidence import _evidence_path_under_root
from .preprocess_card_store import path_file_card_identity_matches
from .repo_knowledge_discovery import _is_test_code_path
from .repo_knowledge_privacy import contains_private_project_data
from .repo_task_handoff import _safe_relative_path
from .treesitter_parser import parse_module_links_batch

_MAX_FILES = 4096
_MAX_FILE_BYTES = 256 * 1024
_MAX_TOTAL_BYTES = 64 * 1024 * 1024
_MAX_RELATIONSHIPS = 8192


def _identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def project_php_graph(con: Any, root: str, *, deadline: float) -> dict[str, Any]:
    """Report source candidates, not a PHP runtime/autoload or business-flow analysis."""
    def unavailable(status: str, *, unparsed: int = 0, parser_failed: int = 0) -> dict[str, Any]:
        return {"status": status, "relationships": [], "evidence": [],
                "unparsed_files": unparsed, "parser_failed_files": parser_failed}

    if con.execute("SELECT 1 FROM projects WHERE root=?", (root,)).fetchone() is None:
        return unavailable("project_unavailable")
    rows = con.execute(
        """SELECT f.path,f.content_hash,f.card_key,c.model FROM file_refs f
           LEFT JOIN content_cards c ON c.card_key=f.card_key
           WHERE f.root=? AND lower(f.path) LIKE '%.php' ORDER BY f.path LIMIT ?""",
        (root, _MAX_FILES + 1),
    ).fetchall()
    if len(rows) > _MAX_FILES:
        return unavailable("scan_limit")

    pending, stamps, revisions = [], [], []
    total_bytes = 0
    for row in rows:
        if time.monotonic() >= deadline:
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
            observed = source.stat()
            total_bytes += observed.st_size
            if observed.st_size > _MAX_FILE_BYTES or total_bytes > _MAX_TOTAL_BYTES:
                return unavailable("scan_limit")
            if not stat.S_ISREG(observed.st_mode):
                return unavailable("source_unavailable")
            with source.open("rb") as stream:
                before = os.fstat(stream.fileno())
                # Path and handle change timestamps differ on Windows. The
                # descriptor must be the same regular file before reading.
                if (not stat.S_ISREG(before.st_mode) or _identity(before)[:4] != _identity(observed)[:4]):
                    return unavailable("source_unavailable")
                raw = stream.read(before.st_size + 1)
                after = os.fstat(stream.fileno())
            if (len(raw) != before.st_size or _identity(before) != _identity(after)
                    or _evidence_path_under_root(root, path, strict=True) != source
                    or _identity(source.stat()) != _identity(observed)
                    or hashlib.sha256(raw).hexdigest() != digest):
                return unavailable("source_unavailable")
            text = raw.decode("utf-8")
            # Tree-sitter rows are LF-based; bare CR cannot be cited using the
            # same physical line locator. Ordinary LF/CRLF remain literal.
            if re.search(r"\r(?!\n)", text):
                return unavailable("unsupported_line_endings")
        except (OSError, UnicodeError, RuntimeError, ValueError):
            return unavailable("source_unavailable")
        pending.append((path, text, digest))
        stamps.append((path, source, _identity(observed)))
        revisions.append((path, digest))

    remaining = deadline - time.monotonic()
    if remaining < 0.1:
        return unavailable("scan_limit")
    batch = parse_module_links_batch([(text, "php") for _, text, _ in pending], timeout=remaining)
    if batch.get("status") != "ok":
        return unavailable(batch.get("status", "parser_unavailable"))
    if len(batch.get("results", [])) != len(pending):
        return unavailable("parser_unavailable")

    files, types = {}, {}
    unparsed = parser_failed = 0
    for (path, text, digest), parsed in zip(pending, batch["results"]):
        if parsed.get("status") == "syntax_error":
            unparsed += 1
            continue
        if parsed.get("status") != "ok" or not isinstance(parsed.get("module_links"), dict):
            unparsed += 1
            parser_failed += 1
            continue
        module = parsed["module_links"]
        if not isinstance(module.get("types"), list) or not isinstance(module.get("callers"), list):
            unparsed += 1
            parser_failed += 1
            continue
        files[path] = (text.split("\n"), digest, module)
        for declaration in module["types"]:
            types.setdefault(declaration["name"].lower(), []).append((path, declaration))
    scanned_files = len(pending)
    del pending
    if unparsed:
        # A missing class declaration could make even an explicit FQ reference
        # ambiguous. Do not claim uniqueness from a partial PHP observation.
        return unavailable("parser_unavailable" if parser_failed else "source_incomplete",
                           unparsed=unparsed, parser_failed=parser_failed)

    evidence, relationships, refs, seen = [], [], {}, set()

    def reference(path: str, location: list[int] | None) -> str | None:
        if location is None:
            return None
        start, end = location
        key = (path, start, end)
        if key in refs:
            return refs[key]
        lines, digest, _ = files[path]
        if not 0 < start <= end <= len(lines) or end - start > 7:
            return None
        quote = "\n".join(lines[start - 1:end]).removesuffix("\r")
        if not quote.strip() or len(quote) > 2048 or contains_private_project_data([path, quote]):
            return None
        ident = f"PHP{len(refs) + 1}"
        refs[key] = ident
        evidence.append({"id": ident, "source": {"path": path, "start_line": start, "end_line": end,
                         "content_digest": digest, "quote": quote}})
        return ident

    def unique_type(type_name: str):
        declarations = types.get(type_name.lower(), [])
        if len(declarations) == 1 and declarations[0][1]["eligible"]:
            return declarations[0]
        return None

    for path, (_, _, module) in files.items():
        for caller in module["callers"]:
            if time.monotonic() >= deadline:
                return unavailable("scan_limit")
            owner = unique_type(caller["type"])
            if owner is None or owner[0] != path:
                continue
            caller_methods = [method for method in owner[1]["methods"]
                              if method["name"].lower() == caller["name"].lower()]
            if len(caller_methods) != 1:
                continue
            for call in caller["calls"]:
                if time.monotonic() >= deadline:
                    return unavailable("scan_limit")
                target_info = unique_type(call["target"])
                if target_info is None:
                    continue
                target, declaration = target_info
                methods = [method for method in declaration["methods"]
                           if method["name"].lower() == call["method"].lower()]
                if len(methods) != 1 or not methods[0]["exported"] or target == path:
                    continue
                method = methods[0]
                ids = [reference(path, owner[1]["span"]), reference(path, caller["span"]),
                       reference(path, call["span"]), reference(target, declaration["span"]),
                       reference(target, method["span"])]
                if owner[1]["namespace_span"] is not None:
                    ids.append(reference(path, owner[1]["namespace_span"]))
                if declaration["namespace_span"] is not None:
                    ids.append(reference(target, declaration["namespace_span"]))
                if call["import_span"] is not None:
                    ids.append(reference(path, call["import_span"]))
                if not all(ids):
                    continue
                ids = list(dict.fromkeys(ids))
                source_entity = f"{path}:{caller['type']}::{caller['name']}"
                target_entity = f"{target}:{declaration['name']}::{method['name']}"
                identity = (source_entity, target_entity, tuple(ids))
                if identity in seen:
                    continue
                seen.add(identity)
                relationships.append({"source_entity": source_entity, "target_entity": target_entity,
                    "statement": f"{caller['name']} contains an explicit static reference to the unique eligible indexed declaration "
                                 f"{declaration['name']}::{method['name']}. Verify runtime and business meaning.",
                    "evidence_ids": ids, "source_candidate": True})
                if len(relationships) > _MAX_RELATIONSHIPS:
                    return unavailable("scan_limit")

    for path, source, identity in stamps:
        if time.monotonic() >= deadline:
            return unavailable("scan_limit")
        try:
            if _evidence_path_under_root(root, path, strict=True) != source or _identity(source.stat()) != identity:
                return unavailable("source_unavailable")
        except OSError:
            return unavailable("source_unavailable")
    # Keep only citations used by an admitted relationship.
    used = {ident for relation in relationships for ident in relation["evidence_ids"]}
    revision = hashlib.sha256(json.dumps(["php-static-graph-v1", revisions], separators=(",", ":")).encode()).hexdigest()
    return {"status": "available", "revision": revision, "scanned_files": scanned_files,
            "unparsed_files": 0, "parser_failed_files": 0,
            "relationships": relationships, "evidence": [item for item in evidence if item["id"] in used]}
