from __future__ import annotations

from collections import Counter
import json
import re
from typing import Any

from .budget import estimate_tokens


_FAILURE_NEEDLES = ("error", "fatal", "exception", "traceback", "failed", "failure",
                    "assert", "panic", "timeout", "segfault")
_OTHER_DIAGNOSTIC_NEEDLES = ("warning", "passed", "success")


def _diagnostic_priority(line: str) -> int:
    low = line.lower()
    if any(needle in low for needle in _FAILURE_NEEDLES):
        return 0
    return 2 if any(needle in low for needle in _OTHER_DIAGNOSTIC_NEEDLES) else 3


def _bound_diagnostic_excerpt(
    lines: list[str], target_tokens: int, priorities: list[int], *, selection_truncated: bool,
) -> str:
    """Keep long log lines from defeating the requested output budget."""
    text = "\n".join(lines)
    budget = max(128, target_tokens)
    marker = "[... diagnostic excerpt truncated ...]"
    complete = text + "\n" + marker if selection_truncated else text
    if estimate_tokens(complete) <= budget:
        return complete
    byte_limit = int(budget * 3.4)
    remaining = byte_limit - len(marker.encode("utf-8")) - 1
    order = sorted(range(len(lines)), key=lambda i: (priorities[i], i))
    kept = {}
    for index in order:
        if remaining < 8:
            break
        raw = lines[index].encode("utf-8", errors="replace")
        # Leave room for another diagnostic line when one line is enormous.
        limit = min(remaining - 1, max(8, byte_limit // 2))
        if len(raw) > limit:
            suffix = b"... [line truncated]"
            raw = raw[:max(0, limit - len(suffix))].decode("utf-8", errors="ignore").encode("utf-8") + suffix
            raw = raw[:limit]
        kept[index] = raw.decode("utf-8", errors="ignore")
        remaining -= len(raw) + 1
    return "\n".join([*(kept[i] for i in sorted(kept)), marker])


def _minify_json_to_budget(text: str, target_tokens: int) -> str | None:
    """Remove only insignificant JSON whitespace from a complete, valid document."""
    # This optional fast path must not add an unbounded parse to large
    # multi-chunk requests. Larger inputs keep the existing compressor route.
    if len(text) > 1_000_000 or text.lstrip(" \t\r\n")[:1] not in ("{", "["):
        return None

    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON object member")
            result[key] = value
        return result

    def reject_constant(_value: str) -> Any:
        raise ValueError("nonfinite JSON number")

    try:
        # Validate the original text first. Parsing only the whitespace-stripped
        # form could accidentally turn invalid adjacent tokens into valid ones.
        text.encode("utf-8")  # The preserved document must remain wire-encodable.
        json.loads(text, parse_int=str, parse_float=str, parse_constant=reject_constant,
                   object_pairs_hook=unique_object)
    except (ValueError, RecursionError):
        return None

    # Keep string tokens verbatim (including escapes/spacing) and never
    # reserialize numbers or object members. Only outside-string JSON
    # whitespace is insignificant.
    compact = re.sub(r'"(?:\\.|[^"\\])*"|[ \t\r\n]+',
                     lambda match: match.group(0) if match.group(0).startswith('"') else "", text)
    return compact if estimate_tokens(compact) <= max(128, target_tokens) else None


def compress_diagnostic_text(text: str, target_tokens: int = 650) -> dict[str, Any]:
    """Compress repetitive diagnostics without an inference call.

    The confidence score stays low for narrative text so callers can use a
    model-backed compressor for general prose.
    """
    lines = text.splitlines()
    if not lines:
        return {"success": True, "text": "", "confidence": 1.0, "deterministic": True}
    compact_json = _minify_json_to_budget(text, target_tokens)
    if compact_json is not None:
        return {
            "success": True, "text": compact_json, "confidence": 1.0,
            "deterministic": True, "lossless": True, "compression_kind": "json_whitespace",
            "original_lines": len(lines), "selected_lines": len(compact_json.splitlines()),
        }
    budget_lines = max(12, int(target_tokens * 4 / 90))
    diagnostic = sum(1 for line in lines[:2000] if _diagnostic_priority(line) < 3)
    repetitive = 1.0 - (len(set(lines[:5000])) / max(1, min(len(lines), 5000)))
    if diagnostic == 0 and repetitive < 0.18:
        return {"success": False, "confidence": 0.2, "reason": "narrative/non-diagnostic input"}
    seen: Counter[str] = Counter()
    important_idx = [i for i, line in enumerate(lines) if _diagnostic_priority(line) < 3]
    indices: set[int] = set()
    for i in important_idx:
        indices.update(range(max(0, i - 1), min(len(lines), i + 2)))
    indices.update(range(min(6, len(lines))))
    indices.update(range(max(0, len(lines) - 6), len(lines)))
    # Select distinct failure lines before repeated failures, other diagnostics
    # and context. Bound the candidate lists and render in original source order.
    groups: list[list[int]] = [[], [], [], []]
    eligible = 0
    counts = Counter(lines)
    for i in sorted(indices):
        line = lines[i]
        if counts[line] > 1:
            seen[line] += 1
            if seen[line] > 2:
                continue
        priority = _diagnostic_priority(line)
        if priority == 0 and seen[line] > 1:
            priority = 1
        eligible += 1
        if len(groups[priority]) < budget_lines:
            groups[priority].append(i)
    ranked = [(priority, i) for priority, group in enumerate(groups) for i in group][:budget_lines]
    ranked.sort(key=lambda item: item[1])
    selected = [f"{i+1}: {lines[i]}" for _, i in ranked]
    priorities = [priority for priority, _ in ranked]
    repeats = [(line, count) for line, count in counts.most_common(8) if count > 2]
    if repeats:
        summary = "REPEATED: " + "; ".join(f"{count}x {line[:120]}" for line, count in repeats)
        selected.append(summary)
        priorities.append(max(1, _diagnostic_priority(summary)))
    confidence = min(0.98, 0.82 + min(0.12, diagnostic * 0.01) + min(0.04, repetitive * 0.08))
    excerpt = _bound_diagnostic_excerpt(
        selected, target_tokens, priorities, selection_truncated=eligible > len(ranked),
    )
    truncated = excerpt != "\n".join(selected)
    return {
        "success": True,
        "text": excerpt,
        "confidence": round(confidence, 4),
        "deterministic": True,
        "original_lines": len(lines),
        "selected_lines": len(excerpt.splitlines()) - int(truncated),
        **({"excerpt_truncated": True} if truncated else {}),
    }
