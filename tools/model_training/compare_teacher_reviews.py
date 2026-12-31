"""Compare two local teacher proposal JSON files. Does not approve or train."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from local_ai_hub.teacher_independent_review import compare_teacher_proposals


def _read(path: Path, limit: int) -> str:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("input exceeds size limit")
    return data.decode("utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--primary", type=Path, required=True)
    parser.add_argument("--secondary", type=Path, required=True)
    parser.add_argument("--source", type=Path, help="authoritative UTF-8 preprocessing source")
    args = parser.parse_args(argv)
    try:
        primary = json.loads(_read(args.primary, 4_000_000))
        secondary = json.loads(_read(args.secondary, 4_000_000))
        source = _read(args.source, 4_000_000) if args.source else None
        receipt = compare_teacher_proposals(primary, secondary, source_text=source)
    except (OSError, UnicodeError, ValueError, RecursionError):
        receipt = {"status": "invalid", "reasons": ["input_unreadable_or_invalid"], "human_approved": False}
    print(json.dumps(receipt, ensure_ascii=False, allow_nan=False, sort_keys=True))
    return 0 if receipt["status"] == "agreement" else 2


if __name__ == "__main__":
    raise SystemExit(main())
