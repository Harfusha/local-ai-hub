"""Measure the complete local CPU decision resolution and prediction path."""
import argparse
from itertools import cycle, islice
import json
from pathlib import Path
import time

from local_ai_hub.decision_artifacts import clear_decision_model_cache, resolve_active_decision
from .qualification import measure_cpu_inference


def benchmark(state: Path, role: str, contract: str, cases: list[dict], iterations: int) -> dict:
    if not cases or type(iterations) is not int or not 1 <= iterations <= 100_000:
        raise ValueError("nonempty cases and 1..100000 iterations are required")
    revisions = set()
    abstentions = 0

    def predict(case):
        nonlocal abstentions
        resolved = resolve_active_decision(state, role=role, contract_version=contract,
                                           legal_options=case["legal_options"])
        if resolved is None:
            raise ValueError("no matching active decision artifact")
        model, revision = resolved
        revisions.add(revision)
        result = model.predict(case["features"], case["legal_options"])
        abstentions += result.suggestion is None

    clear_decision_model_cache()
    start = time.perf_counter_ns()
    predict(cases[0])
    cold_ms = (time.perf_counter_ns() - start) / 1_000_000
    cpu_start = time.process_time()
    metrics = measure_cpu_inference(predict, islice(cycle(cases), iterations), warmups=0)
    cpu_seconds = time.process_time() - cpu_start
    if len(revisions) != 1:
        raise ValueError("active revision changed during benchmark")
    return {**metrics, "role": role, "revision": revisions.pop(), "cold_latency_ms": cold_ms,
            "cpu_seconds": cpu_seconds, "abstentions_including_cold": abstentions}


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
