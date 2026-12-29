"""Observe explicit SQL view dependencies without executing SQL."""
from __future__ import annotations

from bisect import bisect_right
import hashlib
from pathlib import Path
import re
from typing import Any

from .source_business_sql import _IDENTIFIER, _MAX_BYTES, _tokens


def sql_view_evidence(source: Path, expected_digest: str) -> list[dict[str, Any]] | None:
    """Return declarations and explicit FROM/JOIN references in view queries."""
    try:
        with source.open("rb") as stream:
            data = stream.read(_MAX_BYTES + 1)
        if len(data) > _MAX_BYTES or hashlib.sha256(data).hexdigest() != expected_digest:
            return None
        text = data.decode("utf-8-sig")
        if "view" not in text.lower():
            return []
    except (OSError, UnicodeError):
        return None
    tokens = _tokens(text)
    if tokens is None:
        return None
    words = [token.group().upper() for token in tokens]
    lines = [0, *(match.end() for match in re.finditer("\n", text))]
    result: list[dict[str, Any]] = []

    def name_at(index: int, stop: int) -> tuple[str, int] | None:
        if index >= stop or not _IDENTIFIER.fullmatch(tokens[index].group()):
            return None
        name = tokens[index].group()
        index += 1
        while index + 1 < stop and words[index] == "." and _IDENTIFIER.fullmatch(tokens[index + 1].group()):
            name += "." + tokens[index + 1].group()
            index += 2
        return name, index

    def after_parentheses(index: int, stop: int) -> int | None:
        if index >= stop or words[index] != "(":
            return None
        depth = 0
        for k in range(index, stop):
            if words[k] == "(":
                depth += 1
            elif words[k] == ")":
                depth -= 1
                if depth == 0:
                    return k + 1
        return None

    def scope_name(name: str) -> str:
        # Exclude possible CTE bindings even where dialects differ on case folding.
        return name.strip('"').casefold()

    start = 0
    while start < len(tokens):
        stop = start
        while stop < len(tokens) and words[stop] != ";":
            stop += 1
        i = start
        start = stop + 1
        if i >= stop or words[i] != "CREATE":
            continue
        j = i + 1
        if words[j:j + 2] == ["OR", "REPLACE"]:
            j += 2
        materialized = j < stop and words[j] == "MATERIALIZED"
        if materialized:
            j += 1
        if j >= stop or words[j] != "VIEW":
            continue
        parsed = name_at(j + 1, stop)
        if parsed is None:
            continue
        view, j = parsed
        if j < stop and words[j] == "(":
            end = after_parentheses(j, stop)
            if end is None:
                continue
            columns = tokens[j + 1:end - 1]
            if not columns or any(
                (not _IDENTIFIER.fullmatch(token.group())) if index % 2 == 0 else token.group() != ","
                for index, token in enumerate(columns)
            ) or len(columns) % 2 == 0:
                continue
            j = end
        if j + 1 >= stop or words[j] != "AS":
            continue
        if materialized and words[stop - 3:stop] == ["WITH", "NO", "DATA"]:
            stop -= 3
        elif materialized and words[stop - 2:stop] == ["WITH", "DATA"]:
            stop -= 2
        if j + 1 >= stop:
            continue
        query_start = j + 1
        cte_names: set[str] = set()
        if words[query_start] == "WITH":
            k = query_start + 1
            if k < stop and words[k] == "RECURSIVE":
                k += 1
            valid_ctes = True
            while k < stop:
                # CTE names are unqualified. Optional column lists precede AS.
                if not _IDENTIFIER.fullmatch(tokens[k].group()):
                    valid_ctes = False
                    break
                cte_names.add(scope_name(tokens[k].group()))
                k += 1
                if k < stop and words[k] == "(":
                    k = after_parentheses(k, stop) or stop
                if k >= stop or words[k] != "AS":
                    valid_ctes = False
                    break
                k += 1
                if words[k:k + 2] == ["NOT", "MATERIALIZED"]:
                    k += 2
                elif k < stop and words[k] == "MATERIALIZED":
                    k += 1
                if k + 1 >= stop or words[k:k + 2] != ["(", "SELECT"]:
                    valid_ctes = False
                    break
                end = after_parentheses(k, stop)
                if end is None:
                    valid_ctes = False
                    break
                k = end
                if k >= stop or words[k] != ",":
                    break
                k += 1
            if not valid_ctes or k >= stop or words[k] != "SELECT":
                continue
        elif words[query_start] != "SELECT":
            continue
        # Nested WITH scopes may shadow outer CTEs or tables.
        if "WITH" in words[query_start + 1:stop]:
            continue
        header = text[tokens[i].start():tokens[j].end()]
        if len(header) > 500:
            continue
        refs = []
        seen_refs: set[tuple[int, str, str]] = set()
        depth = 0
        valid = True
        selects: dict[int, tuple[bool, bool]] = {}
        for k in range(query_start, stop):
            word = words[k]
            if word == "(":
                depth += 1
            elif word == ")":
                selects.pop(depth, None)
                depth -= 1
                if depth < 0:
                    valid = False
                    break
            elif word == "SELECT":
                selects[depth] = (False, False)
            elif depth in selects and word in {"UNION", "INTERSECT", "EXCEPT"}:
                selects.pop(depth)
            elif depth in selects and word in {"WHERE", "GROUP", "HAVING", "ORDER", "LIMIT", "OFFSET", "WINDOW", "FETCH"}:
                selects[depth] = (selects[depth][0], False)
            elif depth in selects and word in {"FROM", "JOIN"}:
                from_seen, in_from = selects[depth]
                if word == "FROM":
                    if from_seen or (k > 0 and words[k - 1] == "DISTINCT"):
                        continue
                    selects[depth] = (True, True)
                elif not in_from:
                    continue
                if k + 1 >= stop or words[k + 1] in {"ONLY", "LATERAL"}:
                    continue
                target = name_at(k + 1, stop)
                if target is None:
                    continue
                name, end = target
                if "." not in name and scope_name(name) in cte_names:
                    continue
                if end < stop and words[end] == "(":
                    continue  # Table-valued function.
                quote = text[tokens[k].start():tokens[end - 1].end()]
                line = bisect_right(lines, tokens[k].start())
                last_line = bisect_right(lines, tokens[end - 1].end() - 1)
                line_text = text[lines[line - 1]:lines[last_line] if last_line < len(lines) else len(text)].rstrip("\r\n")
                if line_text.count(quote) > 1:
                    quote = line_text  # The citation locator requires a unique match on the line.
                if len(quote) <= 500 and (line, quote, name) not in seen_refs:
                    seen_refs.add((line, quote, name))
                    refs.append({"source_kind": "sql_view_reference", "source_entity": view,
                                 "target_entity": name, "quote": quote,
                                 "line_start": line})
        if not valid or depth:
            continue
        result.append({"source_kind": "sql_view", "title": view, "quote": header,
                       "line_start": bisect_right(lines, tokens[i].start())})
        result.extend(refs)
        if len(result) > 512:
            break
    return result
