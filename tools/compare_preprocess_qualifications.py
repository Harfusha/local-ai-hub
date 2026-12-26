"""Compare existing file-card qualification runs without inference or activation."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from local_ai_hub.model_capability_matrix import execution_identity
from local_ai_hub.task_qualification import evaluate_task_qualification


def compare_runs(baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """Compare only complete, identity-confirmed runs of the same workload."""
    reports = (baseline, candidate)
    receipts = []
    for run in reports:
        if (not isinstance(run, dict) or run.get("complete") is not True
                or run.get("identity_recheck") != "matched" or run.get("measurement_mode") != "live"
                or not isinstance(run.get("scope"), dict) or run["scope"].get("task_kind") != "preprocess"):
            raise ValueError("complete live preprocessing runs with confirmed identity are required")
        if not run.get("host_id") or not run.get("hardware_fingerprint"):
            raise ValueError("verified host and hardware identities are required")
        receipts.append(evaluate_task_qualification(run, reviewed=False)["qualification"])
    if (baseline["scope"] != candidate["scope"]
            or baseline["host_id"] != candidate["host_id"]
            or baseline["hardware_fingerprint"] != candidate["hardware_fingerprint"]
            or receipts[0]["dataset_hash"] != receipts[1]["dataset_hash"]):
        raise ValueError("runs must use the same scope, labelled workload and hardware")

    def summary(run: dict[str, Any], receipt: dict[str, Any]) -> dict[str, Any]:
        identity = execution_identity(run["inventory"])
        measurements = []
        for row in run.get("host_measurements", []):
            if (not isinstance(row, dict) or row.get("measured") is not True
                    or row.get("measurement_kind") != "live"
                    or execution_identity(row) != identity
                    or row.get("host_id") != run["host_id"]
                    or row.get("hardware_fingerprint") != run["hardware_fingerprint"]
                    or row.get("qualification_receipt_id") != receipt["receipt_id"]):
                raise ValueError("host measurement identity does not match the run")
            measurements.append({key: row.get(key) for key in (
                "device", "device_kind", "load_state", "sample_count", "p95_total_ms",
                "peak_ram_bytes", "peak_vram_bytes", "max_context_tokens",
            )})
        return {"run_id": run["run_id"], "model": run["inventory"].get("model"),
                "execution": identity, "metrics": receipt["metrics"],
                "quality_reasons": receipt["ineligibility_reasons"],
                "host_measurements": measurements}

    return {"dataset_hash": receipts[0]["dataset_hash"], "host_id": baseline["host_id"],
            "hardware_fingerprint": baseline["hardware_fingerprint"],
            "baseline": summary(baseline, receipts[0]), "candidate": summary(candidate, receipts[1]),
            "activated": False, "operator_review_required": True}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    try:
        def read(path: Path) -> Any:
            data = path.read_bytes()
            if len(data) > 16 * 1024 * 1024:
                raise ValueError("report exceeds 16 MiB")
            return json.loads(data)
        print(json.dumps(compare_runs(read(args.baseline), read(args.candidate)), indent=2, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.exit(1, f"Comparison unavailable: {exc}\n")


if __name__ == "__main__":
    main()
