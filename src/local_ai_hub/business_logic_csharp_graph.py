"""Resolve explicit C# static calls across verified indexed source files."""
from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Iterator
from typing import Any

from .business_graph_sources import graph_source_error
from .evidence import _evidence_path_under_root
from .preprocess_card_store import path_file_card_identity_matches
from .repo_knowledge_discovery import _is_test_code_path
from .repo_knowledge_privacy import contains_private_project_data
from .repo_task_handoff import _safe_relative_path
from .treesitter_parser import parse_module_links_batch


def project_csharp_graph(con: Any, root: str, *, deadline: float) -> dict[str, Any]:
    def unavailable(status: str) -> dict[str, Any]:
        return {"status": status, "relationships": [], "evidence": []}

    if con.execute("SELECT 1 FROM projects WHERE root=?", (root,)).fetchone() is None:
        return unavailable("project_unavailable")
    rows = con.execute(
        """SELECT f.path,f.content_hash,f.card_key,c.model FROM file_refs f
           LEFT JOIN content_cards c ON c.card_key=f.card_key
           WHERE f.root=? AND lower(f.path) LIKE '%.cs' ORDER BY f.path LIMIT 4097""", (root,),
    ).fetchall()
    if len(rows) > 4096:
        return unavailable("scan_limit")
    pending, stamps, revision_rows = [], [], []
    total_bytes = unparsed = parser_failed = 0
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
        pending.append((path, text, digest))
        stamps.append((path, source, stat, digest))
        revision_rows.append((path, digest))

    remaining = deadline - time.monotonic()
    if remaining < 0.1:
        return unavailable("scan_limit")
    batch = parse_module_links_batch([(text, "csharp") for _, text, _ in pending], timeout=remaining)
    if batch["status"] != "ok":
        return unavailable(batch["status"])
    if len(batch["results"]) != len(pending):
        return unavailable("parser_unavailable")
    files = {}
    types: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for (path, text, digest), parsed in zip(pending, batch["results"]):
        if parsed.get("status") == "unavailable":
            unparsed += 1
            parser_failed += 1
            continue
        if parsed.get("status") == "syntax_error":
            unparsed += 1
            continue
        if parsed.get("status") != "ok" or not isinstance(parsed.get("module_links"), dict):
            return unavailable("parser_unavailable")
        module = parsed["module_links"]
        files[path] = (text.splitlines(), digest, module)
        for declaration in module["types"]:
            types.setdefault(declaration["name"], []).append((path, declaration))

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
        ident = f"CS{len(refs) + 1}"
        refs[key] = ident
        evidence.append({"id": ident, "source": {"path": path, "start_line": start, "end_line": end,
                         "content_digest": digest, "quote": quote}})
        return ident

    def relative_names(name: str, namespace: str, absolute: bool = False) -> set[str]:
        result = {name}
        if not absolute:
            parts = namespace.split(".") if namespace else []
            for index in range(1, len(parts) + 1):
                result.add(".".join([*parts[:index], name]))
        return result

    def candidates(
        caller: dict[str, Any], expression: str, absolute: bool
    ) -> Iterator[tuple[str, str, dict[str, Any] | None]]:
        namespace, usings = caller["namespace"], caller["usings"]
        qualifier, dot, method = expression.rpartition(".")
        if not dot:
            # Unqualified calls are accepted only through an explicit using static.
            for directive in usings:
                if directive["static"] and not directive["alias"]:
                    for name in relative_names(directive["target"], directive["scope"], directive["absolute"]):
                        yield name, method, directive
            return
        if absolute:
            yield qualifier, method, None
            return
        head, separator, tail = qualifier.partition(".")
        aliases = [u for u in usings if u["alias"] == head]
        if aliases:
            if len(aliases) != 1:
                return
            directive = aliases[0]
            expanded = directive["target"] + (separator + tail if separator else "")
            for name in relative_names(expanded, directive["scope"], directive["absolute"]):
                yield name, method, directive
            return
        for name in relative_names(qualifier, namespace):
            yield name, method, None
        for directive in usings:
            if directive["alias"] or directive["static"]:
                continue
            expanded = directive["target"] + "." + qualifier
            for name in relative_names(expanded, directive["scope"], directive["absolute"]):
                yield name, method, directive

    for path, (_, _, module) in files.items():
        for caller in module["callers"]:
            if time.monotonic() >= deadline:
                return unavailable("scan_limit")
            for call in caller["calls"]:
                type_matches = {}
                for name, candidate_method, directive in candidates(caller, call["expression"], call["absolute"]):
                    declarations = types.get(name, [])
                    if not declarations:
                        continue
                    if "." not in call["expression"] and not any(
                        m["name"] == candidate_method for _, decl in declarations for m in decl["methods"]
                    ):
                        continue  # Unqualified using-static calls bind by member name.
                    if name not in type_matches or directive is None:
                        type_matches[name] = (declarations, candidate_method, directive)
                if len(type_matches) != 1:
                    continue
                type_name, (declarations, method_name, directive) = next(iter(type_matches.items()))
                if len(declarations) != 1:
                    continue
                target, declaration = declarations[0]
                methods = [m for m in declaration["methods"] if m["name"] == method_name]
                instance = call.get("receiver")
                if len(methods) != 1 or (not declaration["sealed"] or not methods[0]["instance"]
                                         if instance else not methods[0]["exported"]):
                    continue
                method = methods[0]
                if target == path:
                    continue
                ids = [reference(path, caller["line"], caller["end_line"]), reference(path, call["line"], call["end_line"]),
                       reference(target, declaration["line"], declaration["end_line"]),
                       reference(target, method["line"], method["end_line"])]
                ids.extend(reference(path, start, end) for start, end in caller["namespace_lines"])
                ids.extend(reference(target, start, end) for start, end in declaration["namespace_lines"])
                if directive:
                    ids.append(reference(path, directive["line"], directive["end_line"]))
                if instance:
                    ids.append(reference(path, instance["line"], instance["end_line"]))
                if not all(ids):
                    continue
                relationships.append({"source_entity": f"{path}:{caller['type']}.{caller['name']}",
                    "target_entity": f"{target}:{type_name}.{method_name}",
                    "statement": (f"{caller['name']} directly calls {type_name}.{method_name} on a sealed type."
                                  if instance else f"{caller['name']} directly calls static {type_name}.{method_name}."),
                    "evidence_ids": list(dict.fromkeys(ids)), "source_candidate": True})
                if len(relationships) > 8192:
                    return unavailable("scan_limit")
    source_error = graph_source_error(root, stamps, deadline)
    if source_error:
        return unavailable(source_error)
    revision = hashlib.sha256(json.dumps(["csharp-graph-v1", revision_rows], separators=(",", ":")).encode()).hexdigest()
    return {"status": "available", "revision": revision, "scanned_files": len(pending), "unparsed_files": unparsed,
            "parser_failed_files": parser_failed,
            "relationships": relationships, "evidence": evidence}
