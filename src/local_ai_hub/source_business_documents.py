"""Source-bound requirement observations from Markdown documents."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

DOCUMENT_SUFFIXES = (".md", ".markdown")
_MODAL = re.compile(r"\b(?:must|shall|required to|musí|nesmí|je povinen|je povinna)\b", re.IGNORECASE)
_LIST = re.compile(r"^ {0,3}(?:[-*+] |\d+[.)] )")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def document_requirement_evidence(source: Path, expected_digest: str, limit: int | None) -> list[dict[str, Any]] | None:
    """Return explicit statements, or None when the source cannot be verified."""
    try:
        with source.open("rb") as stream:
            data = stream.read(256 * 1024 + 1)
        if len(data) > 256 * 1024 or hashlib.sha256(data).hexdigest() != expected_digest:
            return None
        lines = data.decode("utf-8-sig").splitlines(keepends=True)
    except (OSError, UnicodeError):
        return None
    result: list[dict[str, Any]] = []
    block: list[str] = []
    start = 0
    fence = ""
    comment = False

    def flush() -> None:
        nonlocal block
        quote = "".join(block).rstrip("\r\n")
        block = []
        if not 4 <= len(quote) <= 440 or not _MODAL.search(quote):
            return
        statement = " ".join(_LIST.sub("", quote, count=1).split())
        result.append({"field": "business_rules", "source_kind": "document_requirement",
                       "value": "Documented requirement, verify runtime behavior: " + statement,
                       "line_start": start, "quote": quote})

    for number, line in enumerate(lines, 1):
        stripped = line.strip()
        if fence:
            marker = _FENCE.match(line)
            if marker and marker.group(1).startswith(fence):
                fence = ""
            continue
        if comment:
            if "-->" in line:
                comment = False
            continue
        if "<!--" in line:
            flush()
            comment = "-->" not in line.split("<!--", 1)[1]
            continue
        marker = _FENCE.match(line)
        if marker:
            flush()
            fence = marker.group(1)
            continue
        if (not stripped or stripped.startswith(("#", ">", "|", "<"))
                or line.startswith(("    ", "\t")) and not block):
            flush()
            continue
        if _LIST.match(line):
            flush()
        elif (block and block[-1].rstrip().endswith((".", "!", "?"))
              and stripped[0].isupper() and _MODAL.search(line)
              and _MODAL.search("".join(block))):
            # Separate complete requirements on adjacent lines while retaining
            # wrapped sentences as one source quote.
            flush()
        if not block:
            start = number
        block.append(line)
        if len("".join(block)) > 440:
            # Discard the whole oversized paragraph, including its continuation.
            block = [" " * 441]
        if limit is not None and len(result) >= limit:
            return result
    flush()
    return result[:limit]
