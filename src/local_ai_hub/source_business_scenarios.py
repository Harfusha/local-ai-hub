"""Extract explicit Gherkin expectations as source observations, never test proof."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

SCENARIO_SUFFIXES = (".feature",)
_SCENARIO = re.compile(r"^\s*(?:Scenario(?: Outline)?|Scénář(?: osnovy)?):\s*\S", re.IGNORECASE)
_STEP = re.compile(r"^\s*(Given|When|Then|And|But|Pokud|Když|Pak|A také|Ale)\s+\S", re.IGNORECASE)
_THEN = {"then", "pak"}
_DOCSTRING = re.compile(r'^\s*("""|```)')


def scenario_expectation_evidence(source: Path, expected_digest: str, limit: int | None) -> list[dict[str, Any]] | None:
    """Return bounded scenario expectations, excluding examples and data tables."""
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
    has_then = False
    oversized = False
    docstring = ""

    def flush() -> None:
        nonlocal block, has_then, oversized
        quote = "".join(block).rstrip("\r\n")
        if has_then and not oversized and 4 <= len(quote) <= 440:
            result.append({"field": "business_rules", "source_kind": "scenario_expectation",
                           "value": ("Scenario expectation, execution unverified: "
                                     + " ".join(quote.split()))[:500],
                           "line_start": start, "quote": quote})
        block, has_then, oversized = [], False, False

    for number, line in enumerate(lines, 1):
        marker = _DOCSTRING.match(line)
        if docstring:
            if marker and marker[1] == docstring:
                docstring = ""
            continue
        if marker:
            flush()
            docstring = marker[1]
            continue
        if _SCENARIO.match(line):
            flush()
            if limit is not None and len(result) >= limit:
                break
            start, block = number, [line]
        elif block:
            if not line.strip():
                if not oversized:
                    block.append(line)
                    oversized = sum(map(len, block)) > 440
                continue
            step = _STEP.match(line)
            if not step:
                flush()
                continue
            has_then |= step[1].casefold() in _THEN
            if not oversized:
                block.append(line)
                oversized = sum(map(len, block)) > 440
    else:
        flush()
    return result if limit is None else result[:max(0, limit)]
