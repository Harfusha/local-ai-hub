"""Pure source-exact structural spans for an opt-in E5 retrieval protocol."""
from __future__ import annotations

import ast
from dataclasses import dataclass
import hashlib
import io
from pathlib import PurePosixPath
import re
import tokenize
from typing import Callable

STRUCTURAL_CONTEXT_PROTOCOL = "source-exact-e5-structural-v1"
_MAX_SOURCE_BYTES = 2_000_000
_MAX_RAW_CHARS = 4500
_MAX_DECLARATION_CHARS = 160
_MAX_CONTEXT_PATH_CHARS = 240


class StructuralSpanError(ValueError):
    """The input cannot be represented within the exact source/token contract."""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class StructuralSpan:
    path: str
    source_sha256: str
    start_char: int
    end_char: int
    start_byte: int
    end_byte: int
    raw: str
    raw_sha256: str
    context: str
    context_sha256: str
    retrieval_sha256: str

    @property
    def retrieval_text(self) -> str:
        return self.context + self.raw


# Only declarations with simple, explicit brace boundaries are recognized.
# Unsupported or ambiguous syntax falls back to path context, not guessed scope.
_BRACE_DECLARATION = re.compile(
    r"^(?:(?:public|private|protected|internal|static|async|export|abstract|sealed)\s+)*"
    r"(?:class\s+[A-Za-z_]\w*|function\s+[A-Za-z_]\w*\s*\([^{}]*\)(?:\s*:\s*[^{}]+)?|"
    r"(?:bool|int|string|void|double|Task\w*)\s+[A-Za-z_]\w*\s*\([^{}]*\))\s*\{\s*$"
)
_QUOTED = re.compile(r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*' ''', re.VERBOSE)


def _declarations(path: str, text: str) -> list[tuple[int, int, str]]:
    lines = re.split(r"(?<=\n)|(?<=\r)(?!\n)", text)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    suffix = PurePosixPath(path).suffix.lower()
    scopes: list[tuple[int, int, str]] = []
    if suffix == ".py":
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError):
            return []
        for node in ast.walk(tree):
            if not isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) or not node.end_lineno:
                continue
            start = offsets[node.lineno - 1]
            # Tokenize only the bounded beginning of the declaration, never
            # include comments/body before the first AST executable statement.
            head = text[start:start + _MAX_DECLARATION_CHARS + 64].lstrip(" \t")
            original_lines = re.split(r"(?<=\n)|(?<=\r)(?!\n)", head)
            normalized = head.replace("\r\n", "\n").replace("\r", "\n")
            header = ""
            depth = 0
            try:
                for token in tokenize.generate_tokens(io.StringIO(normalized).readline):
                    if token.type != tokenize.OP:
                        continue
                    if token.string in "([{":
                        depth += 1
                    elif token.string in ")]}":
                        depth -= 1
                    elif token.string == ":" and depth == 0:
                        line, column = token.end
                        header = ("".join(original_lines[:line - 1]) + original_lines[line - 1][:column]).strip()
                        break
            except (tokenize.TokenError, IndentationError):
                pass
            scopes.append((start, offsets[node.end_lineno], header))
    elif suffix == ".md":
        headings: list[tuple[int, str]] = []
        fence: str | None = None
        for i, line in enumerate(lines):
            marker = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
            if marker:
                if fence is None:
                    fence = marker.group(1)
                elif (marker.group(1)[0] == fence[0] and len(marker.group(1)) >= len(fence)
                      and not line[marker.end():].strip()):
                    fence = None
                continue
            if fence is None and (heading := re.match(r"^ {0,3}#{1,6}\s+[^\r\n]+", line)):
                headings.append((offsets[i], heading.group(0)))
        scopes = [(start, headings[i + 1][0] if i + 1 < len(headings) else len(text), heading)
                  for i, (start, heading) in enumerate(headings)]
    elif suffix in {".ts", ".cs", ".php"}:
        # Conservative rather than an incomplete general-language parser:
        # multiline comments/templates/verbatim strings need a real parser.
        if any(marker in text for marker in ("/*", "`", '@"', '$"', "<<<")):
            return []
        stack: list[tuple[int, int, str]] = []
        depth = 0
        for i, line in enumerate(lines):
            clean = line.strip()
            masked = _QUOTED.sub('""', clean)
            if re.search(r"[\"']", masked.replace('""', '')):
                return []  # Unclosed or unsupported quote syntax.
            masked = masked.split("//", 1)[0]
            if suffix == ".php":
                masked = masked.split("#", 1)[0]
            if (suffix == ".ts" and "/" in masked) or (suffix == ".cs" and masked.startswith("#")):
                return []  # Regex literals or preprocessor branches are ambiguous.
            if _BRACE_DECLARATION.fullmatch(clean):
                stack.append((depth, offsets[i], clean))
            depth += masked.count("{") - masked.count("}")
            if depth < 0:
                return []
            while stack and stack[-1][0] >= depth:
                _, start, header = stack.pop()
                scopes.append((start, offsets[i + 1], header))
        if depth or stack:
            return []
    elif suffix == ".sql":
        # Only the simple CREATE TABLE form with no quoted/comment delimiters
        # that could confuse the terminating semicolon is scoped here.
        if any(marker in text for marker in ("/*", "'", '"', "`", "$$")):
            return []
        if any(";" in line.split("--", 1)[1] for line in lines if "--" in line):
            return []
        for match in re.finditer(r"(?im)^\s*CREATE TABLE\s+[A-Za-z_]\w*\s*\(", text):
            end = text.find(";", match.end())
            statement = text[match.start():end] if end >= 0 else ""
            if statement.rstrip().endswith(")") and statement.count("(") == statement.count(")"):
                scopes.append((match.start(), end + 1, match.group(0).strip()))
    return [(start, end, header) for start, end, header in scopes
            if header and len(header) <= _MAX_DECLARATION_CHARS and header in text]


def _context(path: str, scopes: list[tuple[int, int, str]], start: int, end: int) -> str:
    active = sorted(((a, b, header) for a, b, header in scopes if a <= start and end <= b),
                    key=lambda scope: (scope[0], -scope[1]))
    parts = [f"File: {path}"] if len(path) <= _MAX_CONTEXT_PATH_CHARS else []
    parts.extend(f"Declaration: {header}" for _, _, header in active[-2:])
    return "\n".join(parts) + "\n\n" if parts else ""


def build_structural_spans(
    path: str, source: bytes, *, embedding_tokens: Callable[[str], int],
    reranker_tokens: Callable[[str], int], embedding_limit: int = 512,
    reranker_limit: int = 512, query_reserve: int = 64,
) -> list[StructuralSpan]:
    """Partition strict UTF-8 bytes; token counters include model specials/prefix.

    ``reranker_tokens`` counts the empty-query pair with context+raw. The caller
    must still verify the actual pair at retrieval; reserve is not a guarantee.
    Raw offsets are Unicode-character and original UTF-8-byte coordinates.
    """
    if (not isinstance(path, str) or not path or "\\" in path or ":" in path
            or any(ord(char) < 32 for char in path) or any(part in {"", ".", ".."} for part in path.split("/"))):
        raise StructuralSpanError("expected a normalized relative source path")
    if type(source) is not bytes or len(source) > _MAX_SOURCE_BYTES:
        raise StructuralSpanError("source byte budget exceeded")
    if (any(type(value) is not int for value in (embedding_limit, reranker_limit, query_reserve))
            or embedding_limit < 1 or query_reserve < 0 or reranker_limit <= query_reserve):
        raise StructuralSpanError("invalid tokenizer budget")
    try:
        text = source.decode("utf-8", errors="strict")
    except UnicodeDecodeError as error:
        raise StructuralSpanError("source is not exact UTF-8") from error
    source_hash = _sha(source)
    scopes = _declarations(path, text)
    boundaries = sorted({0, len(text), *(start for start, _, _ in scopes), *(end for _, end, _ in scopes)})

    def fits(context: str, raw: str) -> bool:
        try:
            embed = embedding_tokens(context + raw)
            rerank = reranker_tokens(context + raw)
        except Exception as error:
            raise StructuralSpanError("exact tokenizer count unavailable") from error
        if any(type(value) is not int or value < 1 for value in (embed, rerank)):
            raise StructuralSpanError("exact tokenizer count unavailable")
        return embed <= embedding_limit and rerank <= reranker_limit - query_reserve

    parts: list[tuple[int, int, str]] = []
    for lower, upper in zip(boundaries, boundaries[1:]):
        segment = text[lower:upper]
        if parts and not segment.strip(" \t\r\n}];)"):
            previous_start, previous_end, previous_context = parts[-1]
            if previous_end == lower and upper - previous_start <= _MAX_RAW_CHARS and fits(previous_context, text[previous_start:upper]):
                parts[-1] = (previous_start, upper, previous_context)
                continue
        context = _context(path, scopes, lower, upper)
        if not fits(context, text[lower:lower + 1]):
            # Metadata is optional; never sacrifice raw coverage to a label.
            context = _context(path, [], lower, upper)
            if not fits(context, text[lower:lower + 1]):
                context = ""
        start = lower
        while start < upper:
            end = min(upper, start + _MAX_RAW_CHARS)
            if not fits(context, text[start:end]):
                lo, hi = start + 1, end - 1
                end = start
                while lo <= hi:
                    middle = (lo + hi) // 2
                    if fits(context, text[start:middle]):
                        end, lo = middle, middle + 1
                    else:
                        hi = middle - 1
                if end <= start:
                    raise StructuralSpanError("context leaves no source token budget")
                line_end = text.rfind("\n", start, end)
                if line_end >= start and fits(context, text[start:line_end + 1]):
                    end = line_end + 1
            # Avoid separating the two bytes of a CRLF line ending if possible.
            if end < upper and text[end - 1:end + 1] == "\r\n" and end > start + 1:
                end -= 1
            if not fits(context, text[start:end]):
                raise StructuralSpanError("source span exceeds tokenizer budget")
            parts.append((start, end, context))
            start = end

    spans: list[StructuralSpan] = []
    byte_start = 0
    char_start = 0
    for start, end, context in parts:
        raw = text[start:end]
        raw_bytes = raw.encode("utf-8")
        byte_end = byte_start + len(raw_bytes)
        if start != char_start or source[byte_start:byte_end] != raw_bytes:
            raise StructuralSpanError("non-contiguous or changed source bytes")
        spans.append(StructuralSpan(path, source_hash, start, end, byte_start, byte_end,
                                    raw, _sha(raw_bytes), context, _sha(context.encode("utf-8")),
                                    _sha((context + raw).encode("utf-8"))))
        byte_start, char_start = byte_end, end
    if byte_start != len(source) or char_start != len(text):
        raise StructuralSpanError("incomplete source coverage")
    return spans
