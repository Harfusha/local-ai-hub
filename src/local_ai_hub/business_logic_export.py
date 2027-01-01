"""Export current indexed project business-logic drafts as readable Markdown."""
from __future__ import annotations

import argparse
import errno
from collections.abc import Iterator
from contextlib import closing
import hashlib
import json
from itertools import chain, islice
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import time
from typing import Any

from .preprocess_cards import (
    BUSINESS_SOURCE_SUFFIXES,
    _business_logic_page_digest,
    _project_business_logic_evidence,
    _refresh_project_business_logic_freshness,
    _source_business_logic_candidates,
)


def _text(value: Any) -> str:
    """Keep project-provided text on one Markdown line."""
    if not isinstance(value, str):
        return ""
    value = " ".join(value.split())
    return re.sub(r"([\\`*_[\]<>#|])", r"\\\1", value)


def _section_anchor(path: str, section: str) -> str:
    digest = hashlib.sha256((path + "\0" + section).encode("utf-8")).hexdigest()
    return "business-" + digest


def _collect_sql_graph(
    page: dict[str, Any],
    tables: dict[str, set[tuple[str, int, int]]],
    foreign_keys: set[tuple[str, str, str, int, int]],
) -> None:
    """Collect cited SQL declarations from one verified source page."""
    evidence = {
        item["id"]: item["source"] for item in page.get("evidence", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
        and isinstance(item.get("source"), dict)
    }

    def location(item: dict[str, Any]) -> tuple[str, int, int] | None:
        refs = item.get("evidence_ids")
        if (not isinstance(refs, list) or len(refs) != 1
                or not isinstance(refs[0], str) or refs[0] not in evidence):
            return None
        source = evidence[refs[0]]
        path, start, end = source.get("path"), source.get("start_line"), source.get("end_line")
        if isinstance(path, str) and type(start) is int and type(end) is int and 0 < start <= end:
            return path, start, end
        return None

    for item in page.get("entities", []):
        if not isinstance(item, dict) or not item.get("source_candidate"):
            continue
        title, loc = item.get("title"), location(item)
        if isinstance(title, str) and title and loc:
            tables.setdefault(title, set()).add(loc)
    for item in page.get("relationships", []):
        if not isinstance(item, dict) or not item.get("source_candidate"):
            continue
        source, target, loc = item.get("source_entity"), item.get("target_entity"), location(item)
        if isinstance(source, str) and source and isinstance(target, str) and target and loc:
            foreign_keys.add((source, target, *loc))


def _render_cross_file_sql(
    tables: dict[str, set[tuple[str, int, int]]],
    foreign_keys: set[tuple[str, str, str, int, int]],
) -> Iterator[str]:
    """Render only uniquely resolved, explicitly declared cross-file foreign keys."""
    def cite(loc: tuple[str, int, int]) -> str:
        path, start, end = loc
        return f"{_text(path)}:L{start}-L{end}"

    lines = []
    for source, target, path, start, end in sorted(foreign_keys):
        source_locations, target_locations = tables.get(source, set()), tables.get(target, set())
        if len(source_locations) != 1 or len(target_locations) != 1:
            continue
        source_loc, target_loc = next(iter(source_locations)), next(iter(target_locations))
        if len({source_loc[0], target_loc[0], path}) == 1:
            continue
        lines.append(f"- {_text(source)} → {_text(target)} — foreign key "
                     f"[{cite((path, start, end))}]; tables [{cite(source_loc)}, {cite(target_loc)}]\n")
    if lines:
        yield "\n## Cross-file SQL relationships\n\n"
        yield from lines


def _render_draft(path: str, draft: dict[str, Any]) -> Iterator[str]:
    evidence = {item["id"]: item for item in draft.get("evidence", [])
                if isinstance(item, dict) and isinstance(item.get("id"), str)
                and isinstance(item.get("source"), dict)}

    def citations(ids: Any) -> str:
        if not isinstance(ids, list) or not ids or any(not isinstance(i, str) or i not in evidence for i in ids):
            return ""
        refs = []
        for key in dict.fromkeys(ids):
            source = evidence[key]["source"]
            start, end = source.get("start_line"), source.get("end_line")
            if not isinstance(source.get("path"), str) or type(start) is not int or type(end) is not int:
                return ""
            refs.append(f"{_text(source['path'])}:L{start}-L{end}")
        return " [" + ", ".join(refs) + "]"

    lines: list[str] = []
    summary = _text(draft.get("summary"))
    refs = citations(draft.get("summary_evidence_ids"))
    if summary and refs:
        lines.append(f"**Summary** {summary}{refs}\n")
    for group, heading in (("rules", "Rules"), ("processes", "Processes"),
                           ("entities", "Entities"), ("relationships", "Relationships")):
        items = draft.get(group)
        if not isinstance(items, list):
            continue
        bullets = []
        shown_flows: set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            statement = _text(item.get("statement"))
            refs = citations(item.get("evidence_ids"))
            if not statement or not refs:
                continue
            title = _text(item.get("title"))
            if group == "relationships":
                title = " → ".join(filter(None, (_text(item.get("source_entity")), _text(item.get("target_entity")))))
            label = "Source observation" if item.get("source_candidate") else "Draft"
            bullets.append(f"- {label} — {title + ' — ' if title else ''}{statement}{refs}\n")
            if group == "processes":
                for evidence_id in item["evidence_ids"]:
                    if evidence_id in shown_flows:
                        continue
                    flow = evidence[evidence_id].get("flow")
                    if not isinstance(flow, dict) or not isinstance(flow.get("steps"), list):
                        continue
                    steps = {step["id"]: _text(step.get("title")) for step in flow["steps"][:64]
                             if isinstance(step, dict) and isinstance(step.get("id"), str)
                             and _text(step.get("title"))}
                    if not steps:
                        continue
                    shown_flows.add(evidence_id)
                    bullets.append("  - Observed flow\n")
                    for step_id, step_title in steps.items():
                        bullets.append(f"    - {_text(step_id)} — {step_title}\n")
                    transitions = flow.get("transitions")
                    for edge in transitions[:128] if isinstance(transitions, list) else []:
                        if (not isinstance(edge, dict) or not isinstance(edge.get("from"), str)
                                or not isinstance(edge.get("to"), str)
                                or edge["from"] not in steps or edge["to"] not in steps):
                            continue
                        condition = _text(edge.get("condition"))
                        bullets.append(f"    - {_text(edge['from'])} → {_text(edge['to'])}"
                                       f"{' — ' + condition if condition else ''}\n")
        if bullets:
            lines.extend([f"### {heading}\n", *bullets, "\n"])
    if lines:
        yield f"## {_text(path)}\n\n"
        yield from lines


def _source_observation_pages(root: str, row: Any) -> Iterator[dict[str, Any]]:
    """Read all supported source observations in bounded citation batches."""
    from .evidence import _evidence_path_under_root
    from .preprocess_card_store import path_file_card_identity_matches
    from .repo_knowledge_discovery import _is_test_code_path, _source_publication_items
    from .repo_knowledge_privacy import contains_private_project_data
    from .repo_task_handoff import _safe_relative_path
    from .source_business_guards import _BusinessParserUnavailable
    from .source_business_sequences import describe_call_sequence
    from .source_business_sql import sql_constraint_evidence
    from .source_slice import locate_source_quotes

    path, digest = str(row["path"] or ""), str(row["content_hash"] or "")
    if (not _safe_relative_path(path) or path.startswith(".local-ai-hub/") or _is_test_code_path(path)
            or not path.lower().endswith(BUSINESS_SOURCE_SUFFIXES)
            or not path_file_card_identity_matches(str(row["card_key"] or ""), digest,
                                                   str(row["model"] or ""), root, path)):
        return
    source = _evidence_path_under_root(root, path, strict=True)
    if source is None:
        return
    try:
        rules, transitions, sequences, _, _ = _source_publication_items(str(source), digest)
    except (_BusinessParserUnavailable, OSError):
        return

    def observations():
        for rule in rules:
            yield "rules", rule.get("value"), rule.get("quote"), rule.get("line_start"), None, {}
        for is_transition, fragment in chain(((True, item) for item in transitions),
                                             ((False, item) for item in sequences)):
            evidence = fragment.get("evidence", [])
            flow = fragment.get("process_flow")
            if not evidence or not isinstance(flow, dict):
                continue
            quote = evidence[0]
            if is_transition:
                value = "Observed source decision flow. Verify its domain meaning."
            else:
                value = describe_call_sequence(flow)
            yield "processes", value, quote.get("quote"), quote.get("line_start"), flow, {}
        if source.suffix.lower() == ".sql":
            for kind, options in (("entities", {"tables_only": True}),
                                  ("relationships", {"relationships_only": True})):
                for item in sql_constraint_evidence(source, digest, None, **options) or []:
                    metadata = {key: item[key] for key in ("title", "source_entity", "target_entity") if key in item}
                    yield kind, item.get("value"), item.get("quote"), item.get("line_start"), None, metadata

    items = observations()
    while batch := list(islice(items, 32)):
        valid = [(kind, value, quote, line, flow, metadata) for kind, value, quote, line, flow, metadata in batch
                 if isinstance(value, str) and value.strip() and isinstance(quote, str)
                 and 4 <= len(quote) <= 500 and not contains_private_project_data(
                     {"statement": value, "quote": quote, "flow": flow, "metadata": metadata})]
        if not valid:
            continue
        located = locate_source_quotes(root, path, [item[2] for item in valid], expected_file_sha256=digest,
                                       line_starts=[item[3] for item in valid])
        if located.get("success") is not True or located.get("relative_path") != path:
            return
        page: dict[str, Any] = {"evidence": [], "rules": [], "processes": [], "entities": [], "relationships": []}
        for (kind, value, quote, _line, flow, metadata), match in zip(valid, located.get("matches", [])):
            if match is None:
                continue
            identity = f"source-{len(page['evidence'])}"
            page["evidence"].append({"id": identity, "source": {"path": path, **match},
                                     **({"flow": flow} if flow else {})})
            page[kind].append({"statement": value, "evidence_ids": [identity], "source_candidate": True, **metadata})
        if page["evidence"]:
            yield page


def _read_project_overview(
    con: sqlite3.Connection, root: str,
) -> tuple[str, dict[str, Any] | None, dict[str, Any]]:
    """Read the same bounded project-wide draft that Knowledge exposes."""
    try:
        row = con.execute(
            """SELECT length(CAST(card_json AS BLOB)),
                      CASE WHEN length(CAST(card_json AS BLOB)) <= 1048576
                           THEN json_valid(card_json) END,
                      CASE WHEN length(CAST(card_json AS BLOB)) <= 1048576
                           AND json_valid(card_json)
                           THEN json_extract(card_json, '$.business_logic') END
               FROM project_cards WHERE root=?""", (root,),
        ).fetchone()
    except sqlite3.Error:
        return "store_unavailable", None, {}
    if row is None:
        return "no_project_card", None, {}
    if row[0] is None or row[0] > 1048576:
        return "card_too_large", None, {}
    if row[1] != 1:
        return "invalid_card", None, {}
    try:
        saved = json.loads(row[2]) if row[2] else None
    except (ValueError, TypeError, RecursionError):
        return "invalid_draft", None, {}
    if not isinstance(saved, dict) or saved.get("epistemic_class") != "llm_draft":
        return "no_draft", None, {}
    coverage = saved.get("coverage")
    recorded = dict(coverage) if isinstance(coverage, dict) else {}
    try:
        draft = _refresh_project_business_logic_freshness(root, saved)
    except (OSError, ValueError, TypeError, RecursionError):
        return "source_unavailable", None, recorded
    if draft is None:
        return "no_current_evidence", None, recorded
    return "available", draft, recorded


def _render_project_overview(con: sqlite3.Connection, root: str) -> Iterator[str]:
    """Keep the bounded project draft distinct from the per-file coverage."""
    status, draft, recorded = _read_project_overview(con, root)
    yield '<a id="business-project-draft"></a>\n\n## Project-wide cited draft\n\n'
    if draft is None:
        messages = {
            "store_unavailable": "Project draft storage is unavailable.",
            "no_project_card": "No project-wide synthesis is stored yet.",
            "card_too_large": "Project card exceeds the bounded export read limit.",
            "invalid_card": "Project card is invalid.",
            "invalid_draft": "Stored project draft is invalid.",
            "no_draft": "No admitted project-wide generated draft is stored.",
            "source_unavailable": "Project-wide source verification is unavailable.",
            "no_current_evidence": "No current project-wide cited evidence is available.",
        }
        yield messages[status] + "\n\n"
    else:
        labels = {
            "generated_draft": "Generated draft — review required.",
            "partial_evidence": "Partial cited draft — review required.",
            "evidence_only": "Evidence only — no generated claims.",
            "source_candidates": "Source observations only — review required.",
            "stale_evidence": "Stale evidence — no current generated claims.",
        }
        draft_status = draft.get("status")
        yield (labels.get(draft_status, "Draft generation status is unknown.")
               if isinstance(draft_status, str) else "Draft generation status is unknown.") + "\n\n"
        if draft.get("freshness") == "matching_sources":
            yield "The stored draft's checked sources match. Business meaning still requires review.\n\n"
        else:
            yield ("Some stored draft evidence is stale or unavailable. Only current, supported "
                   "claims and observations are shown.\n\n")
        evidence = [
            item for item in draft.get("evidence", [])
            if isinstance(item, dict) and item.get("freshness") == "matching_source"
            and isinstance(item.get("source"), dict)
            and isinstance(item["source"].get("path"), str)
        ]
        paths = {item["source"]["path"] for item in evidence}
        yield (f"- Current matching excerpts in the bounded project draft: {len(evidence)}\n"
               f"- Source files with matching excerpts in that draft: {len(paths)}\n")
        stale = draft.get("stale_evidence_count")
        if draft.get("freshness") != "matching_sources" and type(stale) is int and stale >= 0:
            yield f"- Stale or unavailable stored excerpts: {stale}\n"
        yield "\n"
        rendered = iter(_render_draft("Project-wide cited draft", draft))
        if next(rendered, None) is not None:
            yield from rendered
        else:
            yield "No current cited project-wide claims or observations are available.\n\n"
    if recorded:
        fields = (
            ("source_files", "source files"),
            ("files_with_current_cards", "then-current file cards"),
            ("files_with_business_evidence", "files with selected business evidence"),
            ("included_count", "included evidence excerpts"),
        )
        values = [f"{recorded[key]} {label}" for key, label in fields
                  if type(recorded.get(key)) is int and recorded[key] >= 0]
        if values:
            yield ("Recorded generation window (historical, not a current inventory): "
                   + "; ".join(values) + ".\n\n")
        if recorded.get("truncated") is True:
            yield "The recorded generation window was truncated.\n\n"


def iter_business_logic_report(con: sqlite3.Connection, root: str) -> Iterator[str]:
    """Stream one registered project's current draft from a read-only index snapshot."""
    if con.execute("SELECT 1 FROM projects WHERE root=?", (root,)).fetchone() is None:
        raise ValueError("Project is not registered in this index")
    yield "# Project business logic\n\n"
    yield ("This report contains unverified drafts and source observations. Citations are relative "
           "to the project root. Coverage is partial and does not prove runtime behavior. "
           "Use the [project index](#business-index) to browse by category.\n\n")
    yield from _render_project_overview(con, root)
    total = with_evidence = with_cached = rendered = 0
    sections: dict[str, list[tuple[str, str]]] = {
        "Summary": [], "Rules": [], "Processes": [], "Entities": [], "Relationships": [],
    }
    cursor = con.execute(
        """SELECT f.path,f.content_hash,f.card_key,c.card_json,c.model
           FROM file_refs f LEFT JOIN content_cards c ON c.card_key=f.card_key
           WHERE f.root=? ORDER BY f.path""", (root,),
    )
    while rows := cursor.fetchmany(32):
        for row in rows:
            total += 1
            inventory = _project_business_logic_evidence(root, [row], total_files=1, max_evidence=64, per_file_limit=64)
            if not inventory.get("evidence"):
                continue
            with_evidence += 1
            digest = _business_logic_page_digest(inventory)
            cached = con.execute(
                """SELECT CASE WHEN length(draft_json)<=4194304 THEN draft_json END AS draft_json
                   FROM project_business_logic_pages WHERE root=? AND path=? AND input_digest=?""",
                (root, row["path"], digest),
            ).fetchone()
            draft = None
            if cached and cached["draft_json"]:
                try:
                    saved = json.loads(cached["draft_json"])
                except (ValueError, TypeError):
                    saved = None
                if isinstance(saved, dict) and saved.get("status") in {"generated_draft", "partial_evidence"}:
                    draft = _refresh_project_business_logic_freshness(root, {**saved, "evidence": inventory["evidence"]})
                    if draft and draft.get("freshness") == "matching_sources":
                        with_cached += 1
                    else:
                        draft = None
            if draft is None:
                draft = _source_business_logic_candidates(inventory, per_kind_limit=64)
            else:
                draft = _source_business_logic_candidates(draft, per_kind_limit=64)
            chunks = iter(_render_draft(str(row["path"]), draft))
            first = next(chunks, None)
            if first is not None:
                rendered += 1
                yield first
                path = str(row["path"])
                for chunk in chunks:
                    section = None
                    if chunk.startswith("**Summary** "):
                        section = "Summary"
                    elif chunk.startswith("### ") and chunk[4:].strip() in sections:
                        section = chunk[4:].strip()
                    if section is not None:
                        anchor = _section_anchor(path, section)
                        sections[section].append((path, anchor))
                        yield f'<a id="{anchor}"></a>\n\n'
                    yield chunk
    yield ("## Coverage\n\n"
           f"- Indexed files inspected: {total}\n"
           f"- Files with current evidence: {with_evidence}\n"
           f"- Files with current cached synthesis: {with_cached}\n"
           f"- Files with displayed claims or observations: {rendered}\n\n"
           "The draft section uses a bounded evidence window. The source appendix follows.\n")

    yield '<a id="business-index"></a>\n\n## Project index\n\n'
    yield "- [Project-wide draft and evidence](#business-project-draft)\n\n"
    if not any(sections.values()):
        yield "No current cited per-file draft sections are available.\n\n"
    for section, entries in sections.items():
        if entries:
            yield f"### {section}\n\n"
            for path, anchor in entries:
                yield f"- [{_text(path)}](#{anchor})\n"
            yield "\n"

    # Draft synthesis has a bounded evidence window. The appendix independently
    # traverses the supported source observations, including those outside it.
    source_files = source_observations = 0
    sql_tables: dict[str, set[tuple[str, int, int]]] = {}
    sql_foreign_keys: set[tuple[str, str, str, int, int]] = set()
    cursor = con.execute(
        """SELECT f.path,f.content_hash,f.card_key,c.model
           FROM file_refs f LEFT JOIN content_cards c ON c.card_key=f.card_key
           WHERE f.root=? ORDER BY f.path""", (root,),
    )
    while rows := cursor.fetchmany(32):
        for row in rows:
            started = False
            for page in _source_observation_pages(root, row):
                if str(row["path"]).lower().endswith(".sql"):
                    _collect_sql_graph(page, sql_tables, sql_foreign_keys)
                rendered_page = iter(_render_draft(str(row["path"]), page))
                if next(rendered_page, None) is None:
                    continue
                if not source_files and not started:
                    yield "\n## Supported source observations\n\n"
                if not started:
                    yield f"### {_text(row['path'])}\n\n"
                    source_files += 1
                    started = True
                source_observations += len(page["evidence"])
                # The file heading is already present for this appendix.
                for chunk in rendered_page:
                    yield (chunk.replace("### Rules\n", "**Rules**\n").replace("### Processes\n", "**Processes**\n")
                           .replace("### Entities\n", "**Entities**\n").replace("### Relationships\n", "**Relationships**\n"))
    yield (f"\nSource appendix files: {source_files}. Observations: {source_observations}.\n"
           "The appendix covers supported production-source extractors within their parser limits.\n")
    yield from _render_cross_file_sql(sql_tables, sql_foreign_keys)
    from .business_logic_sql_graph import project_sql_graph
    from .business_logic_python_graph import project_python_graph
    from .business_logic_js_graph import project_js_graph
    from .business_logic_csharp_graph import project_csharp_graph

    sql_graph = project_sql_graph(con, root, deadline=time.monotonic() + 5.0)
    yield "\n## Cross-file SQL view references\n\n"
    if sql_graph["status"] != "available":
        yield f"SQL view evidence unavailable ({_text(sql_graph['status'])}).\n"
    else:
        sources = {item["id"]: item["source"] for item in sql_graph["evidence"]}
        views = [relation for relation in sql_graph["relationships"]
                 if relation.get("relationship_kind") == "sql_view_reference"]
        if not views:
            yield "No uniquely resolved cross-file view references were found.\n"
        for relation in views:
            citations = [f"{_text(sources[ident]['path'])}:L{sources[ident]['start_line']}"
                         for ident in relation["evidence_ids"]]
            yield (f"- {_text(relation['source_entity'])} → {_text(relation['target_entity'])} "
                   f"[{', '.join(citations)}]\n")

    python_graph = project_python_graph(con, root, deadline=time.monotonic() + 5.0)
    yield "\n## Cross-file Python calls\n\n"
    if python_graph["status"] != "available":
        yield f"Python call evidence unavailable ({_text(python_graph['status'])}).\n"
    else:
        if python_graph["unparsed_files"]:
            yield f"Skipped Python files with unsupported syntax, encoding, or wildcard imports: {python_graph['unparsed_files']}.\n\n"
        if not python_graph["relationships"]:
            yield "No uniquely resolved direct imported calls were found.\n"
        sources = {item["id"]: item["source"] for item in python_graph["evidence"]}
        for relation in python_graph["relationships"]:
            citations = []
            for ident in relation["evidence_ids"]:
                source = sources[ident]
                citations.append(f"{_text(source['path'])}:L{source['start_line']}")
            yield (f"- {_text(relation['source_entity'])} → {_text(relation['target_entity'])} "
                   f"[{', '.join(citations)}]\n")

    from .business_logic_rust_graph import project_rust_graph
    from .business_logic_go_graph import project_go_graph
    from .business_logic_php_graph import project_php_graph

    for title, scan in (("JavaScript and TypeScript", project_js_graph), ("C#", project_csharp_graph),
                        ("Rust", project_rust_graph), ("Go", project_go_graph), ("PHP", project_php_graph)):
        graph = scan(con, root, deadline=time.monotonic() + 15.0)
        if title == "PHP":
            yield "\n## Cross-file PHP static references\n\n"
            yield "Explicit source references only; runtime/autoload and business meaning are not verified.\n\n"
        else:
            yield f"\n## Cross-file {title} calls\n\n"
        if graph["status"] != "available":
            yield f"Call evidence unavailable ({_text(graph['status'])}).\n"
            continue
        if graph.get("parser_failed_files"):
            yield f"Parser unavailable for {graph['parser_failed_files']} files. Call evidence is incomplete.\n\n"
        syntax_errors = graph["unparsed_files"] - graph.get("parser_failed_files", 0)
        if syntax_errors:
            yield f"Skipped files with syntax errors: {syntax_errors}.\n\n"
        if not graph["relationships"]:
            yield "No uniquely resolved direct calls were found.\n"
        sources = {item["id"]: item["source"] for item in graph["evidence"]}
        for relation in graph["relationships"]:
            citations = [f"{_text(sources[ident]['path'])}:L{sources[ident]['start_line']}"
                         for ident in relation["evidence_ids"]]
            yield (f"- {_text(relation['source_entity'])} → {_text(relation['target_entity'])} "
                   f"[{', '.join(citations)}]\n")


def export_project_business_logic(root_path: Path, index_db: Path, output: Path | None = None) -> None:
    """Write a report or raise the underlying error without modifying the index."""
    temporary = None
    try:
        root = str(root_path.resolve(strict=True))
        if not Path(root).is_dir() or not index_db.is_file():
            raise ValueError("Project directory and existing index database are required")
        if output is not None:
            # Refuse an existing directory entry before opening the index or
            # rendering the report. lstat also detects a dangling symlink.
            try:
                output.lstat()
            except FileNotFoundError:
                pass
            else:
                raise FileExistsError(errno.EEXIST, "Business logic export destination already exists", str(output))
        uri = index_db.resolve(strict=True).as_uri() + "?mode=ro"
        if output is None and hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        with closing(sqlite3.connect(uri, uri=True)) as con:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA query_only=ON")
            con.execute("BEGIN")
            if output is None:
                for chunk in iter_business_logic_report(con, root):
                    sys.stdout.write(chunk)
            else:
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                                 dir=output.parent, delete=False) as handle:
                    temporary = Path(handle.name)
                    for chunk in iter_business_logic_report(con, root):
                        handle.write(chunk)
                    handle.flush()
                    os.fsync(handle.fileno())
                # Publish only a complete report, without replacing an existing file.
                os.link(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Registered project directory")
    parser.add_argument("--index-db", type=Path, required=True, help="Hub preprocessing SQLite database")
    parser.add_argument("--output", type=Path, help="New Markdown file; existing files are never replaced")
    args = parser.parse_args(argv)
    try:
        export_project_business_logic(args.root, args.index_db, args.output)
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f"Business logic export failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
