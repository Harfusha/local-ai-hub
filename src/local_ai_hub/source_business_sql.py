"""Conservative observations of declared SQL table constraints."""
from __future__ import annotations

import hashlib
import re
from bisect import bisect_right
from pathlib import Path
from typing import Any

_TOKEN = re.compile(
    r"""\s+|--[^\r\n]*|/\*[\s\S]*?\*/|'(?:''|[^'\\])*'|"(?:""|[^"\\])*"|"""
    r"""[A-Za-z_][A-Za-z_0-9]*|[0-9]+|[(),.;:+*/<>=!%\-]"""
)
_IDENTIFIER = re.compile(r'(?:[A-Za-z_][A-Za-z_0-9]*|"[A-Za-z_][A-Za-z_0-9]*")\Z')
_MAX_BYTES = 256 * 1024


def _tokens(text: str) -> list[re.Match[str]] | None:
    tokens = []
    pos = 0
    while pos < len(text):
        match = _TOKEN.match(text, pos)
        if match is None:
            return None
        value = match.group()
        if value == "/" and text.startswith("/*", pos):
            return None
        if value.startswith("/*") and "/*" in value[2:]:
            return None
        if not value.isspace() and not value.startswith(("--", "/*")):
            tokens.append(match)
            if len(tokens) > 50000:
                return None
        pos = match.end()
    return tokens


def _constraint_kind(words: list[str], index: int) -> str | None:
    word = words[index]
    following = words[index + 1] if index + 1 < len(words) else ""
    if word == "CHECK" and following == "(":
        return "CHECK"
    if word == "UNIQUE":
        return "UNIQUE"
    if (word, following) in {("NOT", "NULL"), ("PRIMARY", "KEY"), ("FOREIGN", "KEY")}:
        return f"{word} {following}"
    if word == "REFERENCES":
        return "REFERENCES"
    return None


def _foreign_key_target(tokens: list[re.Match[str]], words: list[str], index: int, stop: int) -> tuple[str, tuple[str, ...]] | None:
    if words[index:index + 2] != ["FOREIGN", "KEY"]:
        return None
    index += 2
    if index >= stop or words[index] != "(":
        return None
    index += 1
    need_name = True
    columns = []
    while index < stop:
        if need_name and _IDENTIFIER.fullmatch(tokens[index].group()):
            columns.append(tokens[index].group())
            need_name = False
        elif not need_name and words[index] == ",":
            need_name = True
        elif not need_name and words[index] == ")":
            break
        else:
            return None
        index += 1
    if index + 1 >= stop or words[index + 1] != "REFERENCES":
        return None
    index += 2
    return _reference_name(tokens, words, index, stop, tuple(columns))


def _reference_name(tokens: list[re.Match[str]], words: list[str], index: int, stop: int,
                    columns: tuple[str, ...]) -> tuple[str, tuple[str, ...]] | None:
    if index >= stop or not _IDENTIFIER.fullmatch(tokens[index].group()):
        return None
    target = tokens[index].group()
    index += 1
    while index + 1 < stop and words[index] == "." and _IDENTIFIER.fullmatch(tokens[index + 1].group()):
        target += "." + tokens[index + 1].group()
        index += 2
    return target, columns


def _inline_reference(tokens: list[re.Match[str]], words: list[str], first: int,
                      last: int) -> tuple[str, tuple[str, ...]] | None:
    if (first >= last or words[first] in {"CONSTRAINT", "CHECK", "UNIQUE", "PRIMARY", "FOREIGN", "EXCLUDE", "LIKE"}
            or not _IDENTIFIER.fullmatch(tokens[first].group())):
        return None
    depth = 0
    for index in range(first + 1, last):
        word = words[index]
        if word == "(":
            depth += 1
        elif word == ")":
            depth -= 1
        elif depth == 0 and word == "REFERENCES":
            return _reference_name(tokens, words, index + 1, last, (tokens[first].group(),))
    return None


def _relationship(table: str, reference: tuple[str, tuple[str, ...]], quote: str, line: int) -> dict[str, Any]:
    target, columns = reference
    return {"field": "relationships", "source_kind": "sql_foreign_key", "source_entity": table,
            "target_entity": target, "value": f"Table {table} declares a foreign key ({', '.join(columns)}) to {target}. Verify its domain meaning.",
            "quote": quote, "line_start": line}


def _alter_constraint(text: str, tokens: list[re.Match[str]], words: list[str], start: int,
                      line_starts: list[int]) -> dict[str, Any] | None:
    """Observe a single ADD constraint statement with its table in the citation."""
    if start and words[start - 1] != ";":
        return None
    j = start + 1
    if j >= len(words) or words[j] != "TABLE":
        return None
    j += 1
    if words[j:j + 2] == ["IF", "EXISTS"]:
        j += 2
    if j < len(words) and words[j] == "ONLY":
        j += 1
    if j >= len(words) or not _IDENTIFIER.fullmatch(tokens[j].group()):
        return None
    table = tokens[j].group()
    j += 1
    while j + 1 < len(words) and words[j] == "." and _IDENTIFIER.fullmatch(tokens[j + 1].group()):
        table += "." + tokens[j + 1].group()
        j += 2
    if j >= len(words) or words[j] != "ADD":
        return None
    j += 1
    if j < len(words) and words[j] == "CONSTRAINT":
        if j + 1 >= len(words) or not _IDENTIFIER.fullmatch(tokens[j + 1].group()):
            return None
        j += 2
    kind = _constraint_kind(words, j) if j < len(words) else None
    if kind not in {"CHECK", "UNIQUE", "PRIMARY KEY", "FOREIGN KEY"}:
        return None
    stop = min(len(words), j + 256)

    def after_group(index: int) -> int | None:
        if index >= stop or words[index] != "(":
            return None
        depth = 0
        for k in range(index, stop):
            if words[k] == ";":
                return None
            if words[k] == "(":
                depth += 1
            elif words[k] == ")":
                depth -= 1
                if depth == 0:
                    return k + 1 if k > index + 1 else None
        return None

    k = after_group(j + len(kind.split()))
    if k is None:
        return None
    if kind == "FOREIGN KEY":
        if k + 1 >= stop or words[k] != "REFERENCES" or not _IDENTIFIER.fullmatch(tokens[k + 1].group()):
            return None
        k += 2
        while k + 1 < stop and words[k] == "." and _IDENTIFIER.fullmatch(tokens[k + 1].group()):
            k += 2
        if k < stop and words[k] == "(":
            k = after_group(k)
            if k is None:
                return None
    if words[k:k + 2] == ["NOT", "VALID"]:
        k += 2
    if k >= stop or words[k] != ";":
        return None  # Multiple operations and unsupported suffixes stay unobserved.
    quote = text[tokens[start].start():tokens[k].end()]
    if len(quote) > 500:
        return None
    result = {"field": "business_rules", "value": f"Table {table} adds {kind}. Verify its domain meaning.",
              "quote": quote, "line_start": bisect_right(line_starts, tokens[start].start())}
    if kind == "FOREIGN KEY":
        result["target"] = _foreign_key_target(tokens, words, j, k)
        result["table"] = table
    return result


def sql_constraint_evidence(source: Path, expected_digest: str, limit: int | None, *, tables_only: bool = False,
                            relationships_only: bool = False) -> list[dict[str, Any]] | None:
    """Return exact constraint or table-header observations, or None for unsupported SQL."""
    try:
        with source.open("rb") as stream:
            data = stream.read(_MAX_BYTES + 1)
        if len(data) > _MAX_BYTES or hashlib.sha256(data).hexdigest() != expected_digest:
            return None
        text = data.decode("utf-8-sig")
    except (OSError, UnicodeError):
        return None
    tokens = _tokens(text)
    if tokens is None:
        return None
    words = [token.group().upper() for token in tokens]
    line_starts = [0, *(match.end() for match in re.finditer("\n", text))]
    result: list[dict[str, Any]] = []
    scan_budget = 100000
    i = 0
    while i < len(tokens) and (limit is None or len(result) < limit):
        if words[i] == "ALTER" and not tables_only:
            item = _alter_constraint(text, tokens, words, i, line_starts)
            if item is not None and relationships_only:
                if item.get("target"):
                    result.append(_relationship(item["table"], item["target"], item["quote"], item["line_start"]))
            elif item is not None:
                item.pop("target", None)
                item.pop("table", None)
                result.append(item)
            i += 1
            continue
        if words[i] != "CREATE" or ((tables_only or relationships_only) and i and words[i - 1] != ";"):
            i += 1
            continue
        j = i + 1
        if j < len(words) and words[j] in {"TEMP", "TEMPORARY"}:
            j += 1
        if j >= len(words) or words[j] != "TABLE":
            i += 1
            continue
        j += 1
        if words[j:j + 3] == ["IF", "NOT", "EXISTS"]:
            j += 3
        if j >= len(tokens) or not _IDENTIFIER.fullmatch(tokens[j].group()):
            i += 1
            continue
        table = tokens[j].group()
        j += 1
        while j + 1 < len(tokens) and words[j] == "." and _IDENTIFIER.fullmatch(tokens[j + 1].group()):
            table += "." + tokens[j + 1].group()
            j += 2
        if j >= len(tokens) or words[j] != "(":
            i += 1
            continue
        # Split only at table-level commas. Discard incomplete definitions.
        definitions = []
        start, depth, end = j + 1, 0, None
        for k in range(start, len(tokens)):
            scan_budget -= 1
            if scan_budget < 0:
                return None
            if words[k] == "(":
                depth += 1
            elif words[k] == ")":
                if depth == 0:
                    definitions.append((start, k))
                    end = k
                    break
                depth -= 1
            elif words[k] == "," and depth == 0:
                definitions.append((start, k))
                start = k + 1
            elif words[k] == ";" and depth == 0:
                break
        if end is None:
            i += 1
            continue
        if tables_only:
            quote = text[tokens[i].start():tokens[j].end()]
            if end > j + 1 and len(quote) <= 500:
                result.append({"field": "entities", "source_kind": "sql_table", "title": table,
                               "value": f"SQL declares table {table}. Verify its domain meaning.",
                               "quote": quote, "line_start": bisect_right(line_starts, tokens[i].start())})
            i = end + 1
            continue
        if relationships_only:
            for first, last in definitions:
                fk = first + 2 if first < last and words[first] == "CONSTRAINT" else first
                target = _foreign_key_target(tokens, words, fk, last) if fk < last else None
                if target is None:
                    target = _inline_reference(tokens, words, first, last)
                if target is None:
                    continue
                quote = text[tokens[first].start():tokens[last - 1].end()]
                if len(quote) <= 500:
                    result.append(_relationship(table, target, quote, bisect_right(line_starts, tokens[first].start())))
                if limit is not None and len(result) >= limit:
                    break
            i = end + 1
            continue
        for first, last in definitions:
            if first >= last or (limit is not None and len(result) >= limit):
                continue
            definition = words[first:last]
            constraint_start = 2 if definition[0] == "CONSTRAINT" else 0
            table_constraint = (constraint_start < len(definition)
                                and definition[constraint_start] in {"CHECK", "UNIQUE", "PRIMARY", "FOREIGN"})
            if not table_constraint and not _IDENTIFIER.fullmatch(tokens[first].group()):
                continue
            kinds = []
            depth = 0
            for n, word in enumerate(definition):
                if word == "(":
                    depth += 1
                elif word == ")":
                    depth -= 1
                elif depth == 0 and n >= (constraint_start if table_constraint else 1):
                    kind = _constraint_kind(definition, n)
                    if kind and kind not in kinds:
                        kinds.append(kind)
            if not kinds:
                continue
            quote = text[tokens[first].start():tokens[last - 1].end()]
            if not 4 <= len(quote) <= 500:
                continue
            subject = f"Table {table}" if table_constraint else f"Column {tokens[first].group()} in {table}"
            result.append({
                "field": "business_rules",
                "value": f"{subject} declares {', '.join(kinds)}. Verify its domain meaning.",
                "quote": quote,
                           "line_start": bisect_right(line_starts, tokens[first].start()),
            })
        i = end + 1
    return result
