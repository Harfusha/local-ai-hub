"""Resolve explicit Rust module calls against verified indexed source."""
from __future__ import annotations

import hashlib
import json
from pathlib import PurePosixPath
import time
import tomllib
from typing import Any

from .business_graph_sources import graph_source_error
from .evidence import _evidence_path_under_root
from .preprocess_card_store import path_file_card_identity_matches
from .repo_knowledge_discovery import _is_test_code_path
from .repo_knowledge_privacy import contains_private_project_data
from .repo_task_handoff import _safe_relative_path
from .treesitter_parser import parse_module_links_batch


def project_rust_graph(con: Any, root: str, *, deadline: float) -> dict[str, Any]:
    def unavailable(status: str) -> dict[str, Any]:
        return {"status": status, "relationships": [], "evidence": []}

    if con.execute("SELECT 1 FROM projects WHERE root=?", (root,)).fetchone() is None:
        return unavailable("project_unavailable")
    rows = con.execute(
        """SELECT f.path,f.content_hash,f.card_key,c.model FROM file_refs f
           LEFT JOIN content_cards c ON c.card_key=f.card_key
           WHERE f.root=? AND lower(f.path) LIKE '%.rs' ORDER BY f.path LIMIT 4097""", (root,)
    ).fetchall()
    if len(rows) > 4096:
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
        revisions.append((path, digest))
    remaining = deadline - time.monotonic()
    if remaining < 0.1:
        return unavailable("scan_limit")
    batch = parse_module_links_batch([(text, "rust") for _, text, _ in pending], timeout=remaining)
    if batch["status"] != "ok":
        return unavailable(batch["status"])
    if len(batch["results"]) != len(pending):
        return unavailable("parser_unavailable")
    # Even an unparseable alternate module file makes the Rust path ambiguous.
    indexed_paths = {path for path, _, _ in pending}
    files, unparsed, parser_failed = {}, 0, 0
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
        files[path] = (text.splitlines(), digest, parsed["module_links"])

    # Follow explicit external modules from conventional Cargo roots.
    # A file reachable from multiple crates must resolve identically in all of them.
    modules: dict[tuple[str, tuple[str, ...]], str] = {}
    module_visible: dict[tuple[str, tuple[str, ...]], bool] = {}
    contexts: dict[str, list[tuple[str, tuple[str, ...]]]] = {}
    roots: list[str] = []
    manifests: dict[str, dict[str, Any] | None] = {}
    candidates = [path for path in files if PurePosixPath(path).name in {"lib.rs", "main.rs"}
                  and PurePosixPath(path).parent.name == "src"]
    for crate in candidates:
        manifest = str(PurePosixPath(crate).parent.parent / "Cargo.toml")
        if manifest not in manifests:
            row = con.execute(
                """SELECT f.content_hash,f.card_key,c.model FROM file_refs f
                   LEFT JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=? AND f.path=?""",
                (root, manifest),
            ).fetchone()
            manifests[manifest] = None
            if row is not None:
                digest = str(row["content_hash"])
                if not path_file_card_identity_matches(str(row["card_key"] or ""), digest,
                                                       str(row["model"] or ""), root, manifest):
                    return unavailable("source_unavailable")
                source = _evidence_path_under_root(root, manifest, strict=True)
                if source is None:
                    return unavailable("source_unavailable")
                try:
                    stat = source.stat()
                    if stat.st_size > 64 * 1024:
                        continue
                    with source.open("rb") as stream:
                        raw = stream.read(64 * 1024 + 1)
                    if len(raw) != stat.st_size or hashlib.sha256(raw).hexdigest() != digest:
                        return unavailable("source_unavailable")
                    text = raw.decode("utf-8-sig")
                    parsed_config = tomllib.loads(text)
                except (OSError, UnicodeError, tomllib.TOMLDecodeError):
                    continue
                if not isinstance(parsed_config.get("package"), dict):
                    continue
                files[manifest] = (text.splitlines(), digest, {})
                stamps.append((manifest, source, stat, digest))
                revisions.append((manifest, digest))
                manifests[manifest] = parsed_config
        config = manifests[manifest]
        if not config:
            continue
        package = config["package"]
        if str(package.get("edition", "2015")) not in {"2018", "2021", "2024"}:
            continue
        if PurePosixPath(crate).name == "lib.rs":
            lib = config.get("lib", {})
            if (not isinstance(lib, dict) or package.get("autolib") is False
                    or lib.get("path", "src/lib.rs") != "src/lib.rs"):
                continue
        elif package.get("autobins") is False or "bin" in config:
            continue
        roots.append(crate)
    for crate in roots:
        queue: list[tuple[tuple[str, ...], str, PurePosixPath]] = [((), crate, PurePosixPath(crate).parent)]
        seen = set()
        while queue:
            if time.monotonic() >= deadline:
                return unavailable("scan_limit")
            parts, path, directory = queue.pop()
            if parts in seen:
                continue
            seen.add(parts)
            modules[(crate, parts)] = path
            contexts.setdefault(path, []).append((crate, parts))
            for declaration in files[path][2]["modules"]:
                name = declaration["name"]
                candidates = [str(directory / (name + ".rs")), str(directory / name / "mod.rs")]
                found = [candidate for candidate in candidates if candidate in indexed_paths]
                if len(found) == 1 and found[0] in files:
                    child = found[0]
                    module_visible[(crate, (*parts, name))] = declaration["crate_visible"]
                    queue.append(((*parts, name), child, directory / name))

    evidence, relationships = [], []
    refs: dict[tuple[str, int, int], str] = {}

    def reference(path: str, start: int, end: int) -> str | None:
        key = (path, start, end)
        if key in refs:
            return refs[key]
        lines, digest, _ = files[path]
        if not 0 < start <= end <= len(lines) or end - start > 7:
            return None
        quote = "\n".join(lines[start - 1:end])
        if not quote.strip() or len(quote) > 2048 or contains_private_project_data([path, quote]):
            return None
        ident = f"RS{len(refs) + 1}"
        refs[key] = ident
        evidence.append({"id": ident, "source": {"path": path, "start_line": start, "end_line": end,
                         "content_digest": digest, "quote": quote}})
        return ident

    def resolve(
        crate: str, current: tuple[str, ...], expression: str
    ) -> tuple[str, dict[str, Any]] | None:
        base: tuple[str, ...]
        parts = expression.split("::")
        if parts[0] == "crate":
            base, parts = (), parts[1:]
        elif parts[0] == "self":
            base, parts = current, parts[1:]
        elif parts[0] == "super":
            base = current
            while parts and parts[0] == "super":
                if not base:
                    return None
                base, parts = base[:-1], parts[1:]
        else:
            base = current
        if not parts:
            return None
        target_parts = (*base, *parts[:-1])
        for index in range(1, len(target_parts) + 1):
            visible = module_visible.get((crate, target_parts[:index]))
            if visible is None or (not visible and current[:index - 1] != target_parts[:index - 1]):
                return None
        target = modules.get((crate, target_parts))
        if target is None:
            return None
        matches = [f for f in files[target][2]["functions"] if f["name"] == parts[-1] and f["public"]]
        return (target, matches[0]) if len(matches) == 1 else None

    for path, (_, _, module) in files.items():
        if path not in contexts:
            continue
        imports: dict[str, list[dict[str, Any]]] = {}
        for imp in module["imports"]:
            imports.setdefault(imp["alias"], []).append(imp)
        for caller in module["functions"]:
            if time.monotonic() >= deadline:
                return unavailable("scan_limit")
            for call in caller["calls"]:
                expression = call["path"]
                first, separator, rest = expression.partition("::")
                imported = None
                if first not in {"crate", "self", "super"} and first in imports:
                    if len(imports[first]) != 1:
                        continue
                    imported = imports[first][0]
                    if imported["path"].split("::")[0] not in {"crate", "self", "super"}:
                        continue
                    expression = imported["path"] + (separator + rest if separator else "")
                results = [resolve(crate, current, expression) for crate, current in contexts[path]]
                if not results or results[0] is None:
                    continue
                target, function = results[0]
                if target == path or any(result is None or result[0] != target for result in results):
                    continue
                ids = [reference(path, *caller["line"]), reference(path, *call["line"]),
                       reference(target, *function["line"])]
                if imported:
                    ids.append(reference(path, *imported["line"]))
                # Cite the module declarations along every target path.
                for crate, current in [*contexts[target], *contexts[path]]:
                    manifest = str(PurePosixPath(crate).parent.parent / "Cargo.toml")
                    manifest_lines = files[manifest][0]
                    package_line = next((i for i, line in enumerate(manifest_lines, 1)
                                         if line.strip() == "[package]"), 0)
                    ids.append(reference(manifest, package_line, package_line))
                    edition_line = 0
                    for number in range(package_line + 1, len(manifest_lines) + 1):
                        line = manifest_lines[number - 1].strip()
                        if line.startswith("["):
                            break
                        if line.partition("=")[0].strip() == "edition":
                            edition_line = number
                            break
                    ids.append(reference(manifest, edition_line, edition_line))
                    previous = crate
                    for index, part in enumerate(current):
                        declarations = [m for m in files[previous][2]["modules"] if m["name"] == part]
                        if len(declarations) != 1:
                            ids.append(None)
                            break
                        ids.append(reference(previous, *declarations[0]["line"]))
                        previous = modules[(crate, current[:index + 1])]
                ids = list(dict.fromkeys(ids))
                if not all(ids) or len(ids) > 12:
                    continue
                relationships.append({"source_entity": f"{path}:{caller['name']}",
                    "target_entity": f"{target}:{function['name']}",
                    "statement": f"{caller['name']} directly calls {target}:{function['name']}.",
                    "evidence_ids": list(dict.fromkeys(ids)), "source_candidate": True})
                if len(relationships) > 8192:
                    return unavailable("scan_limit")
    source_error = graph_source_error(root, stamps, deadline)
    if source_error:
        return unavailable(source_error)
    revision = hashlib.sha256(json.dumps(["rust-graph-v2", revisions], separators=(",", ":")).encode()).hexdigest()
    return {"status": "available", "revision": revision, "scanned_files": len(pending), "unparsed_files": unparsed,
            "parser_failed_files": parser_failed,
            "relationships": relationships, "evidence": evidence}
