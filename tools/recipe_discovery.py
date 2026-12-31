"""Build a non-executing recipe discovery plan from supplied evidence."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from local_ai_hub.recipe_discovery import build_recipe_discovery_plan


def _read_input(path: str, *, hardware_detector=None, state_dir: str | None = None) -> dict[str, Any]:
    try:
        raw = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
        value = json.loads(raw)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read JSON input: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError("input must be a JSON object")
    hardware = value.get("hardware")
    detected_hardware = None
    if hardware is None:
        if hardware_detector is None:
            from local_ai_hub.recipe_discovery_hardware import detect_recipe_discovery_hardware
            hardware_detector = detect_recipe_discovery_hardware
        detected_hardware = hardware_detector()
        hardware = detected_hardware
    elif not isinstance(hardware, dict):
        raise ValueError("hardware must be a JSON object")
    role = value.get("role")
    if not isinstance(role, str) or not role.strip():
        raise ValueError("role must be a non-empty string")
    candidate_catalog = value.get("candidate_catalog")
    if candidate_catalog is not None:
        if candidate_catalog != "selected_stock_models" or value.get("candidates") is not None:
            raise ValueError("candidate_catalog must be selected_stock_models and cannot be combined with caller candidates")
        from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates
        candidates = selected_stock_recipe_candidates(role.strip())
    else:
        candidates = value.get("candidates")
        if not isinstance(candidates, list) or not all(isinstance(item, dict) for item in candidates):
            raise ValueError("candidates must be a list of JSON objects")
    measurements = value.get("measurements", [])
    if not isinstance(measurements, list) or not all(isinstance(item, dict) for item in measurements):
        raise ValueError("measurements must be a list of JSON objects")
    benchmark_suite = value.get("benchmark_suite")
    if benchmark_suite is not None and not isinstance(benchmark_suite, dict):
        raise ValueError("benchmark_suite must be a JSON object")
    priority = value.get("priority", ["quality", "speed", "energy"])
    if not isinstance(priority, list) or not all(isinstance(item, str) for item in priority):
        raise ValueError("priority must be a list of strings")
    persisted_attempts: list[str] = []
    if state_dir is not None:
        state_path = Path(state_dir)
        if not state_path.is_absolute():
            raise ValueError("--state-dir must be an absolute path")
        from local_ai_hub.recipe_candidate_store import RecipeCandidateStore
        persisted_attempts = RecipeCandidateStore(state_path).list_persisted_experiment_ids()
    supplied_attempts = value.get("attempted_experiment_ids", [])
    if isinstance(supplied_attempts, list) and all(
        isinstance(item, str) and item.strip() for item in supplied_attempts
    ):
        attempted_experiment_ids = sorted(set(supplied_attempts) | set(persisted_attempts))
    else:
        attempted_experiment_ids = supplied_attempts
    result = build_recipe_discovery_plan(
        hardware=hardware,
        candidates=candidates,
        role=role.strip(),
        measurements=measurements,
        benchmark_suite=benchmark_suite,
        priority=priority,
        attempted_experiment_ids=attempted_experiment_ids,
    )
    if candidate_catalog == "selected_stock_models":
        from local_ai_hub.recipe_discovery_alternatives import plan_discovery_alternatives

        result["discovery_next_steps"] = plan_discovery_alternatives(
            result, candidates, local_model_paths=value.get("local_model_paths"),
        )
        result["catalog_sources"] = {
            "catalog": "selected_stock_models",
            "state": "source_declarations_only",
            "availability_verified": False,
            "activation_authorized": False,
            "external_distribution_allowed": False,
            "profiles": [
                {
                    "candidate_id": candidate["id"],
                    "artifact_set_sha256": candidate["artifact_set_sha256"],
                    "artifact_provenance": candidate["artifact_provenance"],
                    "runtime_identity": candidate.get("runtime_identity"),
                    "runtime_distribution_manifest": candidate["runtime_distribution_manifest"],
                }
                for candidate in candidates
            ],
        }
    from local_ai_hub.recipe_candidate_store import RecipeCandidateStore
    from local_ai_hub.recipe_experiment_scheduler import plan_recipe_discovery_experiments

    store = RecipeCandidateStore(Path(state_dir)) if state_dir is not None else None
    result["experiment_schedule_plan"] = plan_recipe_discovery_experiments(
        store,
        result,
        max_experiments=value.get("max_experiments", result["benchmark"]["max_experiments"]),
    )
    result["hardware_evidence"] = {
        "source": "local_detection" if detected_hardware is not None else "caller_supplied",
        "verified_physical_device": False,
        "snapshot": detected_hardware,
    }
    result["attempt_history"] = {
        "source": ("caller_and_local_store" if value.get("attempted_experiment_ids") and persisted_attempts
                   else "caller_supplied" if value.get("attempted_experiment_ids")
                   else "local_store" if persisted_attempts else "none"),
        "verified_receipts": False,
        "persistent": bool(persisted_attempts),
        "store_read_succeeded": state_dir is not None,
        "stored_id_count": len(persisted_attempts),
    }
    return result


def _record_attempt(input_path: str, state_dir: str) -> dict[str, Any]:
    state_path = Path(state_dir)
    if not state_path.is_absolute():
        raise ValueError("--state-dir must be an absolute path")
    raw = sys.stdin.read() if input_path == "-" else Path(input_path).read_text(encoding="utf-8")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("experiment input must be a JSON object")
    from local_ai_hub.recipe_candidate_store import RecipeCandidateStore

    record = RecipeCandidateStore(state_path).record_experiment(
        value.get("candidate"), value.get("spec"), outcome=value.get("outcome"),
    )
    return {"experiment": record, "execution": {"performed": False, "activation_performed": False}}


def _get_attempt(experiment_id: str, state_dir: str) -> dict[str, Any]:
    state_path = Path(state_dir)
    if not state_path.is_absolute():
        raise ValueError("--state-dir must be an absolute path")
    from local_ai_hub.recipe_candidate_store import RecipeCandidateStore

    return {"experiment": RecipeCandidateStore(state_path).find_experiment(experiment_id)}


def _inspect_task_qualification(input_path: str) -> dict[str, Any]:
    raw = sys.stdin.read() if input_path == "-" else Path(input_path).read_text(encoding="utf-8")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("task qualification input must be a JSON object")
    candidate, spec = value.get("candidate"), value.get("spec")
    if not isinstance(candidate, dict) or not isinstance(spec, dict):
        raise ValueError("candidate and spec are required")
    from local_ai_hub.recipe_task_qualification_adapter import inspect_task_qualification_for_recipe

    return {
        "inspection": inspect_task_qualification_for_recipe(
            candidate, spec, value.get("run"), value.get("qualification"),
            run_artifact_id=value.get("run_artifact_id"),
        ),
    }


def _plan_experiments(input_path: str, state_dir: str) -> dict[str, Any]:
    state_path = Path(state_dir)
    if not state_path.is_absolute():
        raise ValueError("--state-dir must be an absolute path")
    raw = sys.stdin.read() if input_path == "-" else Path(input_path).read_text(encoding="utf-8")
    value = json.loads(raw)
    if not isinstance(value, dict) or not isinstance(value.get("experiments"), list):
        raise ValueError("experiment plan must contain an experiments array")
    from local_ai_hub.recipe_candidate_store import RecipeCandidateStore
    from local_ai_hub.recipe_experiment_scheduler import plan_recipe_experiment_schedule

    return {
        "schedule": plan_recipe_experiment_schedule(
            RecipeCandidateStore(state_path), value["experiments"],
            max_experiments=value.get("max_experiments", 8),
        ),
    }


def _list_candidates(state_dir: str) -> dict[str, Any]:
    state_path = Path(state_dir)
    if not state_path.is_absolute():
        raise ValueError("--state-dir must be an absolute path")
    from local_ai_hub.recipe_candidate_store import RecipeCandidateStore

    return {
        "candidate_versions": RecipeCandidateStore(state_path).list_versions(),
        "execution": {"performed": False, "activation_performed": False},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create recipe discovery plans or list persisted portable recipe candidates."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--input", default="-", help="JSON input file, or - for stdin (default: -)")
    mode.add_argument("--list-candidates", action="store_true", help="list persisted recipe candidate versions")
    mode.add_argument("--record-attempt", metavar="JSON", help="persist an experiment attempt from JSON file or stdin")
    mode.add_argument("--get-attempt", metavar="SHA256", help="read an experiment by portable identity")
    mode.add_argument("--inspect-task-qualification", metavar="JSON",
                      help="report missing recipe proof in task qualification JSON, without trusting it")
    mode.add_argument("--plan-experiments", metavar="JSON",
                      help="plan exact baseline-first experiment identities without running them")
    parser.add_argument("--state-dir", help="absolute Hub state directory for candidate or experiment operations")
    parser.add_argument("--output", help="write JSON result to this file (default: stdout)")
    args = parser.parse_args(argv)
    try:
        if args.list_candidates:
            if not args.state_dir:
                parser.error("--state-dir is required with --list-candidates")
            result = _list_candidates(args.state_dir)
        elif args.record_attempt is not None:
            if not args.state_dir:
                parser.error("--state-dir is required with --record-attempt")
            result = _record_attempt(args.record_attempt, args.state_dir)
        elif args.get_attempt is not None:
            if not args.state_dir:
                parser.error("--state-dir is required with --get-attempt")
            result = _get_attempt(args.get_attempt, args.state_dir)
        elif args.inspect_task_qualification is not None:
            result = _inspect_task_qualification(args.inspect_task_qualification)
        elif args.plan_experiments is not None:
            if not args.state_dir:
                parser.error("--state-dir is required with --plan-experiments")
            result = _plan_experiments(args.plan_experiments, args.state_dir)
        else:
            result = _read_input(args.input, state_dir=args.state_dir)
        output = json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        if args.output:
            Path(args.output).write_text(output, encoding="utf-8")
        else:
            sys.stdout.write(output)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
