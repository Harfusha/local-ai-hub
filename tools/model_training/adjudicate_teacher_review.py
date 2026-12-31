"""Inspect or explicitly adjudicate one local teacher review."""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

from local_ai_hub.teacher_adjudication import adjudicate_review, review_detail


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--queue-id", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--model-revision", required=True)
    parser.add_argument("--primary-sha256", required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--show-proposals", action="store_true", help="Print private proposals locally")
    action.add_argument("--decision", choices=("primary", "secondary", "reject"))
    parser.add_argument("--confirm-human-review", action="store_true")
    parser.add_argument("--expected-revision", type=int)
    parser.add_argument("--reviewer")
    parser.add_argument("--reason")
    args = parser.parse_args(argv)
    if not args.database.is_absolute() or not args.database.is_file() or args.database.is_symlink():
        parser.error("database must be an existing absolute local file")
    store = SimpleNamespace(path=args.database)
    key = (args.queue_id, args.model, args.model_revision, args.primary_sha256)
    try:
        if args.show_proposals:
            result = review_detail(store, *key, retrieval_authorized=True)
        else:
            result = adjudicate_review(store, *key, expected_revision=args.expected_revision,
                                       decision=args.decision, reviewer=args.reviewer, reason=args.reason,
                                       human_confirmed=args.confirm_human_review)
    except (ValueError, KeyError, PermissionError, OSError, sqlite3.Error) as exc:
        parser.exit(2, f"Review failed: {type(exc).__name__}\n")
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
