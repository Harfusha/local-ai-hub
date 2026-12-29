"""Resolve explicit calls to exported Go functions in the same indexed module."""
from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any

from .business_graph_sources import graph_source_error
from .evidence import _evidence_path_under_root
from .preprocess_card_store import path_file_card_identity_matches
from .repo_knowledge_discovery import _is_test_code_path
from .repo_knowledge_privacy import contains_private_project_data
from .repo_task_handoff import _safe_relative_path
from .treesitter_parser import parse_module_links_batch


def _module_directive(text: str) -> tuple[str, int, int] | None:
    """Read one module path, retaining the complete directive for citation."""
    found = None
    lines = iter(enumerate(text.splitlines(), 1))
    for start, line in lines:
        directive = line.partition("//")[0].strip()
        if not re.match(r"module(?:[ \t(]|$)", directive):
            continue
        if found is not None:
            return None
        value = directive[len("module"):].strip()
        end = start
        if value == "(":
            value = ""
            for end, block_line in lines:
                token = block_line.partition("//")[0].strip()
                if not token:
                    continue
                if token == ")":
                    break
                if value:
                    return None
                value = token
            else:
                return None
        path = re.fullmatch(r'("?)((?:[\w.~+-]+/)*[\w.~+-]+)\1', value, re.ASCII)
        if not path:
            return None
        found = (path.group(2), start, end)
    return found


def project_go_graph(con: Any, root: str, *, deadline: float) -> dict[str, Any]:
    def unavailable(status: str) -> dict[str, Any]:
        return {"status": status, "relationships": [], "evidence": []}

    if con.execute("SELECT 1 FROM projects WHERE root=?", (root,)).fetchone() is None:
        return unavailable("project_unavailable")
    rows = con.execute(
        """SELECT f.path,f.content_hash,f.card_key,c.model FROM file_refs f
           LEFT JOIN content_cards c ON c.card_key=f.card_key
           WHERE f.root=? AND (lower(f.path) LIKE '%.go' OR lower(f.path) LIKE '%go.mod')
           ORDER BY f.path LIMIT 4097""", (root,)
    ).fetchall()
    if len(rows) > 4096:
        return unavailable("scan_limit")
    pending, stamps, revisions = [], [], []
    module_paths: dict[str, tuple[str, int, int] | None] = {}
    manifests: dict[str, tuple[str, str]] = {}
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
        stamps.append((path, source, stat, digest))
        revisions.append((path, digest))
        if path.rsplit("/", 1)[-1] == "go.mod":
            # Even an unsupported directive blocks inheritance from an outer module.
            module_paths[path.rpartition("/")[0]] = _module_directive(text)
            manifests[path] = (text, digest)
            continue
        pending.append((path, text, digest))
    parsed = parse_module_links_batch([(text, "go") for _, text, _ in pending],
                                      timeout=deadline - time.monotonic())
    if parsed["status"] != "ok" or len(parsed["results"]) != len(pending):
        return unavailable(parsed.get("status", "parser_unavailable"))
    files = {}
    unparsed = parser_failed = 0
    for (path, text, digest), result in zip(pending, parsed["results"]):
        if result.get("status") == "unavailable":
            unparsed += 1
            parser_failed += 1
            continue
        if result.get("status") == "syntax_error":
            unparsed += 1
            continue
        if result.get("status") != "ok" or not isinstance(result.get("module_links"), dict):
            return unavailable("parser_unavailable")
        files[path] = (text.splitlines(), digest, result["module_links"])

    # One module prefix per file, chosen by the nearest enclosing go.mod.
    module_for = {}
    for path in files:
        directory = path.rsplit("/", 1)[0] if "/" in path else ""
        parents = ["/".join(directory.split("/")[:i]) for i in range(len(directory.split("/")), -1, -1)]
        for parent in parents:
            if parent in module_paths:
                directive = module_paths[parent]
                if directive is not None:
                    prefix, first_line, last_line = directive
                    manifest = f"{parent}/go.mod" if parent else "go.mod"
                    module_for[path] = (parent, prefix, manifest, first_line, last_line)
                break
    package_names_by_dir: dict[tuple[str, str], set[str]] = {}
    exported_functions: dict[tuple[str, str, str, str], list[tuple[str, dict[str, Any]]]] = {}
    for target, (_, _, target_module) in files.items():
        target_scope = module_for.get(target)
        if target_scope is None:
            continue
        base = target_scope[0]
        target_dir = target.rsplit("/", 1)[0] if "/" in target else ""
        relative_dir = target_dir[len(base):].lstrip("/") if base else target_dir
        package_name = str(target_module.get("package") or "")
        if package_name:
            package_names_by_dir.setdefault((base, relative_dir), set()).add(package_name)
        for function in target_module.get("functions", []):
            name = function.get("name")
            if isinstance(name, str) and name[:1].isupper():
                key = (base, relative_dir, package_name, name)
                exported_functions.setdefault(key, []).append((target, function))
    evidence, relationships = [], []
    refs: dict[tuple[str, int, int], str] = {}

    def reference(path: str, start: int, end: int) -> str | None:
        if path in manifests:
            manifest_text, digest = manifests[path]
            lines = manifest_text.splitlines()
        elif path in files:
            lines, digest, _ = files[path]
        else:
            return None
        key = (path, start, end)
        if key in refs:
            return refs[key]
        if not 0 < start <= end <= len(lines) or end - start > 7:
            return None
        quote = "\n".join(lines[start - 1:end])
        if not quote.strip() or len(quote) > 2048 or contains_private_project_data([path, quote]):
            return None
        ident = f"GO{len(refs) + 1}"
        refs[key] = ident
        evidence.append({"id": ident, "source": {"path": path, "start_line": start, "end_line": end,
                         "content_digest": digest, "quote": quote}})
        return ident

    for path, (_, _, module) in files.items():
        current = module_for.get(path)
        if current is None:
            continue
        for caller in (*module.get("functions", []), *module.get("methods", [])):
            for call in caller["calls"]:
                base, prefix, manifest, first_line, last_line = current
                resolved = []
                for imported in module["imports"]:
                    if imported["path"] != prefix and not imported["path"].startswith(prefix + "/"):
                        continue
                    package_dir = imported["path"][len(prefix):].lstrip("/")
                    package_names = package_names_by_dir.get((base, package_dir), set())
                    if imported["alias"] is None:
                        package_names = {name for name in package_names if name == call["alias"]}
                    elif imported["alias"] != call["alias"]:
                        continue
                    for package_name in package_names:
                        for target, function in exported_functions.get(
                                (base, package_dir, package_name, call["name"]), []):
                            resolved.append((imported, package_dir, target, function))
                if len(resolved) != 1:
                        continue
                imported, package_dir, target, function = resolved[0]
                if target == path:
                    continue
                ids = [reference(path, *caller["line"]), reference(path, *call["line"]),
                       reference(target, *function["line"]), reference(path, *imported["line"])]
                ids.append(reference(manifest, first_line, last_line))
                if not all(ids):
                    continue
                relationships.append({"source_entity": f"{path}:{caller['name']}",
                    "target_entity": f"{target}:{function['name']}",
                    "statement": f"{caller['name']} directly calls {function['name']} from Go package {package_dir}.",
                    "evidence_ids": list(dict.fromkeys(ids)), "source_candidate": True})
    # Parsing can span an in-place edit with unchanged size and restored mtime.
    source_error = graph_source_error(root, stamps, deadline)
    if source_error:
        return unavailable(source_error)
    revision = hashlib.sha256(json.dumps(["go-graph-v2", revisions], separators=(",", ":")).encode()).hexdigest()
    return {"status": "available", "revision": revision, "scanned_files": len(pending), "unparsed_files": unparsed,
            "parser_failed_files": parser_failed,
            "relationships": relationships, "evidence": evidence}
