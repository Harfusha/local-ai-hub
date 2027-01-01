"""Measure the complete local CPU decision resolution and prediction path."""
import argparse
from itertools import cycle, islice
import json
from pathlib import Path
import sys
import time

from local_ai_hub.decision_artifacts import clear_decision_model_cache, resolve_active_decision
from .qualification import measure_cpu_inference


def _process_memory() -> dict:
    """Process-wide samples; peak is lifetime high-water mark when available."""
    rss = peak = None
    peak_source = None
    try:
        import psutil
        info = psutil.Process().memory_info()
        rss = info.rss
        peak = getattr(info, "peak_wset", None)
        if peak is not None:
            peak_source = "windows_peak_working_set"
    except (ImportError, OSError):
        pass
    except Exception as exc:
        # psutil errors can include access restrictions on some hosts.
        if type(exc).__module__.split(".")[0] != "psutil":
            raise
    if peak is None and sys.platform in ("linux", "darwin"):
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if sys.platform == "linux":
            peak *= 1024
        peak_source = "process_max_rss"
    return {"rss_bytes": rss, "lifetime_peak_bytes": peak, "peak_source": peak_source}


def benchmark(state: Path, role: str, contract: str, cases: list[dict], iterations: int,
              *, model_store_dir: Path | None = None) -> dict:
    if not cases or type(iterations) is not int or not 1 <= iterations <= 100_000:
        raise ValueError("nonempty cases and 1..100000 iterations are required")
    revisions = set()
    abstentions = 0

    def predict(case):
        nonlocal abstentions
        resolved = resolve_active_decision(state, role=role, contract_version=contract,
                                           legal_options=case["legal_options"],
                                           model_store_dir=model_store_dir)
        if resolved is None:
            raise ValueError("no matching active decision artifact")
        model, revision = resolved
        revisions.add(revision)
        result = model.predict(case["features"], case["legal_options"])
        abstentions += result.suggestion is None

    clear_decision_model_cache()
    memory_before = _process_memory()
    start = time.perf_counter_ns()
    predict(cases[0])
    cold_ms = (time.perf_counter_ns() - start) / 1_000_000
    memory_cold = _process_memory()
    cpu_start = time.process_time()
    metrics = measure_cpu_inference(predict, islice(cycle(cases), iterations), warmups=0)
    cpu_seconds = time.process_time() - cpu_start
    memory_warm = _process_memory()
    if len(revisions) != 1:
        raise ValueError("active revision changed during benchmark")
    return {**metrics, "role": role, "revision": revisions.pop(), "cold_latency_ms": cold_ms,
            "cpu_seconds": cpu_seconds, "abstentions_including_cold": abstentions,
            "process_memory": {"before_cold": memory_before, "after_cold": memory_cold,
                               "after_warm": memory_warm,
                               "scope": "whole_process_lifetime_peak_not_model_exclusive"}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--role", required=True)
    parser.add_argument("--contract", required=True)
    parser.add_argument("--cases", type=Path, required=True, help="local JSON array of features and legal_options")
    parser.add_argument("--iterations", type=int, default=100)
    args = parser.parse_args()
    print(json.dumps(benchmark(args.state, args.role, args.contract,
                               json.loads(args.cases.read_text(encoding="utf-8")), args.iterations), allow_nan=False))


if __name__ == "__main__":
    main()
