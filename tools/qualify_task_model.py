"""Run bounded local task cases, then explicitly review and activate their evidence.

Examples:
  python -m tools.qualify_task_model --run --cases suite.json --model MODEL \
      --state-dir /ABS/HUB/STATE --timeout-seconds 300 --max-calls 40 --output run.json
  python -m tools.qualify_task_model --report run.json --state-dir /ABS/HUB/STATE \
      --reviewed --activate --host-evidence measured-host.json

No weights are downloaded. Running and reviewing are separate commands so a
new model response cannot approve itself. A qualification without compatible
live host measurements remains unavailable for automatic inference.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
from typing import Any

from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.benchmark import HardwareBenchmarkRunner
from local_ai_hub.config import load_config
from local_ai_hub.managed_routes import managed_model_names
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.scheduler import AffinityScheduler
from local_ai_hub.task_qualification import persist_task_qualification, profile_evidence_rows, run_task_cases
from local_ai_hub.vram_balancer import VRAMBalancer
from tools.local_model_eval_tool_harness import _loopback_url


def _read_json(path: Path) -> Any:
    data = path.read_bytes()
    if len(data) > 16 * 1024 * 1024:
        raise ValueError("evaluation input exceeds 16 MiB")

    def reject_constant(value: str) -> None:
        raise ValueError(f"non-finite JSON value: {value}")

    return json.loads(data, parse_constant=reject_constant)


def _evaluation_provider(config: dict[str, Any], args: argparse.Namespace) -> str:
    """Select one explicit local backend in the private evaluation copy."""
    if args.ollama_url and args.llama_cpp_url:
        raise ValueError("choose one local provider URL")
    requested = args.provider
    if requested == "magnitude":
        settings = config.get("magnitude", {})
        if (args.ollama_url or args.llama_cpp_url or not isinstance(settings, dict)
                or settings.get("enabled") is not True or settings.get("model") != args.model):
            raise ValueError("Magnitude requires the exact explicitly configured route and no provider URL")
        return "magnitude"
    if args.ollama_url:
        if requested == "llama_cpp":
            raise ValueError("--ollama-url conflicts with --provider llama_cpp")
        requested = "ollama"
    if args.llama_cpp_url:
        if requested == "ollama":
            raise ValueError("--llama-cpp-url conflicts with --provider ollama")
        requested = "llama_cpp"
    native = config.setdefault("llama_cpp", {})
    ollama = config.setdefault("ollama", {})
    if requested == "auto":
        mapped = native.get("models", {})
        explicit_native = (native.get("mode", "auto") != "off" and isinstance(mapped, dict)
                           and args.model in mapped and (native.get("managed_with_ollama") is not True
                               or args.model in managed_model_names(native)))
        requested = "llama_cpp" if ollama.get("enabled") is False or explicit_native else "ollama"
    native["managed_with_ollama"] = False
    native["fallback_to_ollama"] = False
    if requested == "ollama":
        ollama["enabled"] = True
        native["mode"] = "off"
        if args.ollama_url:
            config["server"]["ollama_url"] = _loopback_url(args.ollama_url)
    else:
        ollama["enabled"] = False
        if native.get("mode") == "off":
            native["mode"] = "auto"
        if args.llama_cpp_url:
            native["mode"] = "auto"
            models = native.setdefault("models", {})
            models[args.model] = {**models.get(args.model, {}), "url": _loopback_url(args.llama_cpp_url)}
    return requested


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", action="store_true", help="Execute the explicitly supplied held-out local cases")
    mode.add_argument("--report", type=Path, help="Review an existing raw evaluation report")
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--cases", type=Path)
    parser.add_argument("--model")
    parser.add_argument("--recipe-experiment-id", help="Canonical lowercase SHA-256 identity from recipe discovery")
    parser.add_argument("--provider", choices=("auto", "ollama", "llama_cpp", "magnitude"), default="auto",
                        help="Preserve the configured backend unless explicitly selected")
    parser.add_argument("--ollama-url", help="Explicit local Ollama endpoint for this evaluation only")
    parser.add_argument("--llama-cpp-url", help="Already running local native endpoint for this evaluation only")
    parser.add_argument("--cpu-threads", type=int, help="Explicit CPU thread count, 1-256; native must match the actual process")
    parser.add_argument("--timeout-seconds", type=float)
    parser.add_argument("--max-calls", type=int)
    parser.add_argument("--warm", action="store_true", help="Measure a resident model; native cold runs require a verified managed CPU load plan")
    parser.add_argument("--output", type=Path, help="New raw evaluation JSON file")
    parser.add_argument("--reviewed", action="store_true", help="I reviewed all raw labelled case results")
    parser.add_argument("--activate", action="store_true", help="Atomically update the local capability evidence")
    parser.add_argument("--host-evidence", type=Path, help="Existing live host measurement records for this exact execution")
    args = parser.parse_args()
    if not args.state_dir.is_absolute() or not args.state_dir.is_dir():
        parser.error("--state-dir must be an absolute existing Hub state directory")
    if args.recipe_experiment_id is not None and not args.run:
        parser.error("--recipe-experiment-id requires --run")
    if args.run and (args.reviewed or args.activate or args.host_evidence):
        parser.error("review and activation require a subsequent --report command")
    if args.run and any(value is None for value in (args.cases, args.model, args.timeout_seconds, args.max_calls, args.output)):
        parser.error("--run requires --cases, --model, --timeout-seconds, --max-calls and --output")
    if args.activate and not args.reviewed:
        parser.error("--activate requires explicit --reviewed evidence")
    if args.output is not None and args.output.exists():
        parser.error("--output must be a new path; existing evaluation evidence is preserved")
    scheduler = None
    try:
        config = deepcopy(load_config(args.config))
        config.setdefault("server", {})["state_dir"] = str(args.state_dir)
        if args.run:
            # --run explicitly authorizes this evaluation candidate/backend;
            # the copy neither changes installed defaults nor grants routing.
            provider = _evaluation_provider(config, args)
            config["server"]["request_timeout_seconds"] = args.timeout_seconds
            runtime = OllamaRuntime(config)
            balancer = VRAMBalancer(config)
            runtime.vram_balancer = balancer
            if provider == "ollama":
                balancer.status(force=True)
            scheduler = AffinityScheduler(runtime, config)
            runner = HardwareBenchmarkRunner(args.state_dir / "benchmarks.json", runtime=runtime,
                                             scheduler=scheduler, vram_balancer=balancer, config=config)
            run_options = {"provider": provider} if provider != "ollama" else {}
            if args.cpu_threads is not None:
                run_options["cpu_threads"] = args.cpu_threads
            report = run_task_cases(runner, _read_json(args.cases), model=args.model,
                                    timeout_seconds=args.timeout_seconds, max_calls=args.max_calls,
                                    calibrate_cold=not args.warm,
                                    **({"recipe_experiment_id": args.recipe_experiment_id}
                                       if args.recipe_experiment_id is not None else {}), **run_options)
            with args.output.open("x", encoding="utf-8") as handle:
                json.dump(report, handle, ensure_ascii=False, indent=2, allow_nan=False)
        else:
            report = _read_json(args.report)
            if args.host_evidence is not None:
                report["host_measurements"] = _read_json(args.host_evidence)
        result = persist_task_qualification(ArtifactStore(args.state_dir), config, report,
                                            reviewed=args.reviewed, activate=args.activate)
        result["profile_evidence"] = profile_evidence_rows([report], qualifications=[result["qualification"]])
    except (OSError, ValueError, TypeError) as exc:
        parser.exit(1, f"Task qualification not activated: {exc}\n")
    finally:
        if scheduler is not None:
            scheduler.close()
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
