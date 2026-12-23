"""Compare supplied calling-agent outcomes offline, without starting any inference.

Example:
  python -m tools.evaluate_caller_outcomes --records /ABS/caller-runs.json \
      --manifest /ABS/resolved-capabilities.json --output /ABS/new-comparison.json

The optional manifest matches reported executions to a supplied snapshot.
An optional evidence root checks local receipt hashes and record fields.
Neither check authenticates provider measurements or creates a qualification.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from local_ai_hub.caller_outcome_evaluation import evaluate_caller_outcomes, load_bounded_json


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--records", type=Path, required=True, help="Supplied live paired outcome records (at most 16 MiB)")
    parser.add_argument("--manifest", type=Path, help="Optional resolved schema2 manifest snapshot (at most 4 MiB)")
    parser.add_argument("--evidence-root", type=Path, help="Verify relative local run receipts under this directory")
    parser.add_argument("--output", type=Path, help="New report file; default prints the report to stdout")
    args = parser.parse_args(argv)
    try:
        bundle = load_bounded_json(args.records)
        manifest = load_bounded_json(args.manifest, max_bytes=4 * 1024 * 1024) if args.manifest else None
        report = evaluate_caller_outcomes(bundle, manifest=manifest, evidence_root=args.evidence_root)
        encoded = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        if args.output:
            with args.output.open("x", encoding="utf-8") as handle:
                handle.write(encoded)
            print(json.dumps({"status": report["status"], "record_count": report["record_count"],
                              "output": str(args.output), "inference_performed": False}))
        else:
            print(encoded, end="")
    except (OSError, ValueError, TypeError) as exc:
        parser.exit(1, f"Caller outcome comparison rejected: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
