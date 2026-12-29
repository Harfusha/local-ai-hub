"""Compare existing file-card qualification runs without inference or activation."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from local_ai_hub.model_capability_matrix import execution_identity
from local_ai_hub.task_qualification import _host_observations, evaluate_task_qualification


def _verified_buckets(run: dict[str, Any], receipt_id: str) -> dict[tuple[Any, ...], list[str]]:
    """Replay the producer on recorded samples, never probing the measurement host."""
    scope = run["scope"]
    hardware = run.get("hardware") or {}
    gpu_names = tuple(str(gpu.get("name") or gpu.get("gpu_name") or "")
                      for gpu in hardware.get("gpus", []) if isinstance(gpu, dict))

    def replay(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
        # The producer writes its observed device back into inventory.
        rows = _host_observations(
            cases, dict(run["inventory"]), scope=scope, receipt_id=receipt_id,
            hardware_fingerprint=run["hardware_fingerprint"], gpu_names=gpu_names,
            latency_budget_ms=scope.get("latency_budget_ms"),
        )
        for row in rows:
            if row["device_kind"] == "cpu":
                # platform.machine() on the review machine may differ from the recorded host.
                row["device"] = run["inventory"]["device"]
        return rows

    def canonical(rows: list[dict[str, Any]]) -> list[str]:
        return sorted(json.dumps(row, sort_keys=True, allow_nan=False) for row in rows)

    members: dict[tuple[Any, ...], list[str]] = {}
    try:
        if canonical(replay(run["cases"])) != canonical(run["host_measurements"]):
            raise ValueError("host measurement placement or metrics disagree with case evidence")
        for case in run["cases"]:
            for row in replay([case]):
                key = (row["device"], row["load_state"], row["max_context_tokens"])
                members.setdefault(key, []).append(case["id"])
    except (AttributeError, KeyError, TypeError, OverflowError) as exc:
        raise ValueError("invalid host measurement evidence") from exc
    return {key: sorted(ids) for key, ids in members.items()}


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
        receipt = evaluate_task_qualification(run, reviewed=False)["qualification"]
        receipts.append(receipt)
        if (type(run.get("requested_case_count")) is not int
                or run["requested_case_count"] != len(run["cases"])
                or any(case.get("measurement_kind") != "live" for case in run["cases"])):
            raise ValueError("all requested cases must have live observations")
        # The receipt's dataset hash covers all labelled IDs, even when the
        # evaluator skips a case. Require the complete scored set on both sides.
        if receipt["metrics"]["case_count"] != len(run["cases"]):
            raise ValueError("all workload cases must have verified dispatch and scored outcomes")
        for case in run["cases"]:
            measurement = case.get("measurement")
            if (not isinstance(measurement, dict)
                    or measurement.get("transport_success") is not True
                    or measurement.get("response_received") is not True):
                raise ValueError("workload cases require recorded transport and response evidence")
        if not isinstance(run.get("host_measurements"), list):
            raise ValueError("host measurements must be a list")

    def workload(run: dict[str, Any]) -> dict[str, tuple[Any, ...]]:
        # Ollama uses num_ctx directly. Native and Magnitude can also record
        # explicit allocation or request limits for the same context.
        output_budget = run["scope"].get("max_output_tokens")
        if type(output_budget) is not int or not 64 <= output_budget <= 4096:
            raise ValueError("preprocessing workload requires a 64-4096 token output budget")
        limits = {}
        for case in run["cases"]:
            context = case.get("num_ctx")
            values = (
                case.get("input_tokens"), case.get("output_limit"), context,
                case.get("requested_context_tokens", context),
                case.get("allocated_context_tokens", context),
            )
            if any(type(value) is not int or value <= 0 for value in values):
                raise ValueError("workload token counts and limits must be positive integers")
            if case["output_limit"] != output_budget:
                raise ValueError("workload output limit differs from the declared scope")
            limits[case["id"]] = values
        return limits

    if (baseline["scope"] != candidate["scope"]
            or baseline.get("suite_version") != candidate.get("suite_version")
            or workload(baseline) != workload(candidate)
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
            kind = row.get("device_kind")
            device = row.get("device")
            if (kind not in ("cpu", "gpu") or not isinstance(device, str)
                    or not device.startswith(f"{kind}:") or not device.split(":", 1)[1].strip()
                    or device != run["inventory"].get("device")
                    or row.get("load_state") not in ("cold", "warm")
                    or any(type(row.get(key)) is not int or row[key] <= 0
                           for key in ("sample_count", "max_context_tokens", "concurrency"))):
                raise ValueError("unverified host measurement placement or sample bucket")
            measurements.append({key: row.get(key) for key in (
                "device", "device_kind", "load_state", "sample_count", "concurrency", "p95_total_ms",
                "peak_ram_bytes", "peak_vram_bytes", "max_context_tokens",
            )})
        if measurements:
            members = _verified_buckets(run, receipt["receipt_id"])
            for row in measurements:
                row["case_ids"] = members[(row["device"], row["load_state"], row["max_context_tokens"])]
        return {"run_id": run["run_id"], "model": run["inventory"].get("model"),
                "execution": identity, "metrics": receipt["metrics"],
                "quality_reasons": receipt["ineligibility_reasons"],
                "host_measurements": measurements}

    def buckets(summary_row: dict[str, Any]) -> list[tuple[Any, ...]]:
        return sorted(tuple(row[key] for key in (
            "device", "device_kind", "load_state", "sample_count", "concurrency", "max_context_tokens", "case_ids",
        )) for row in summary_row["host_measurements"])

    left, right = summary(baseline, receipts[0]), summary(candidate, receipts[1])
    if buckets(left) != buckets(right):
        raise ValueError("runs must use the same placement, load state and sample buckets")
    return {"dataset_hash": receipts[0]["dataset_hash"], "host_id": baseline["host_id"],
            "hardware_fingerprint": baseline["hardware_fingerprint"],
            "baseline": left, "candidate": right,
            "quality_only": not left["host_measurements"],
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
