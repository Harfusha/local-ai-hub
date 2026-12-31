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


def _read_input(path: str, *, hardware_detector=None) -> dict[str, Any]:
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
    candidates = value.get("candidates")
    if not isinstance(candidates, list) or not all(isinstance(item, dict) for item in candidates):
        raise ValueError("candidates must be a list of JSON objects")
    role = value.get("role")
    if not isinstance(role, str) or not role.strip():
        raise ValueError("role must be a non-empty string")
    measurements = value.get("measurements", [])
    if not isinstance(measurements, list) or not all(isinstance(item, dict) for item in measurements):
        raise ValueError("measurements must be a list of JSON objects")
    benchmark_suite = value.get("benchmark_suite")
    if benchmark_suite is not None and not isinstance(benchmark_suite, dict):
        raise ValueError("benchmark_suite must be a JSON object")
    priority = value.get("priority", ["quality", "speed", "energy"])
    if not isinstance(priority, list) or not all(isinstance(item, str) for item in priority):
        raise ValueError("priority must be a list of strings")
    result = build_recipe_discovery_plan(
        hardware=hardware,
        candidates=candidates,
        role=role.strip(),
        measurements=measurements,
        benchmark_suite=benchmark_suite,
        priority=priority,
    )
    result["hardware_evidence"] = {
        "source": "local_detection" if detected_hardware is not None else "caller_supplied",
        "verified_physical_device": False,
        "snapshot": detected_hardware,
    }
    return result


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
    parser.add_argument("--state-dir", help="absolute Hub state directory (required with --list-candidates)")
    parser.add_argument("--output", help="write JSON result to this file (default: stdout)")
    args = parser.parse_args(argv)
    try:
        if args.list_candidates:
            if not args.state_dir:
                parser.error("--state-dir is required with --list-candidates")
            result = _list_candidates(args.state_dir)
        else:
            if args.state_dir:
                parser.error("--state-dir requires --list-candidates")
            result = _read_input(args.input)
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
