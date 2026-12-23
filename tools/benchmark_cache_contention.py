"""Compare MemoryLRUCache latency against a read-only Git baseline.

This microbenchmark uses only in-memory entries. It does not open Hub state,
invoke a model, persist measurements, or enforce a performance threshold.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Type

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_ai_hub.cache import MemoryLRUCache as WorkingMemoryLRUCache


def _baseline_cache(revision: str, temp_dir: Path) -> tuple[str, Type[Any]]:
    commit = subprocess.run(
        ["git", "rev-parse", "--verify", f"{revision}^{{commit}}"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    source = subprocess.run(
        ["git", "show", f"{commit}:src/local_ai_hub/cache.py"],
        cwd=ROOT,
        check=True,
        capture_output=True,
    ).stdout
    baseline_path = temp_dir / "cache_baseline.py"
    baseline_path.write_bytes(source)
    spec = importlib.util.spec_from_file_location(
        "local_ai_hub._cache_contention_baseline", baseline_path,
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("could not load baseline cache module")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return commit, module.MemoryLRUCache


def _measure(
    cache_type: Type[Any],
    *,
    mode: str,
    workers: int,
    iterations: int,
    rounds: int,
) -> dict[str, int | float]:
    latencies: list[int] = []
    wall_times: list[int] = []
    for _ in range(rounds):
        cache = cache_type(max_entries=max(64, workers * 2), ttl_seconds=3600, shards=16)
        for index in range(workers):
            key = "hot" if mode == "hot" else f"key-{index}"
            cache.set(key, 0)
        barrier = threading.Barrier(workers)
        per_worker: list[list[int]] = [[] for _ in range(workers)]

        def worker(index: int) -> None:
            key = "hot" if mode == "hot" else f"key-{index}"
            barrier.wait(timeout=10)
            for iteration in range(iterations):
                started = time.perf_counter_ns()
                cache.get(key)
                if iteration % 4 == 0:
                    cache.set(key, iteration)
                per_worker[index].append(time.perf_counter_ns() - started)

        started = time.perf_counter_ns()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(worker, range(workers)))
        wall_times.append(time.perf_counter_ns() - started)
        latencies.extend(sample for worker_samples in per_worker for sample in worker_samples)

    ordered = sorted(latencies)
    p50 = ordered[len(ordered) // 2]
    p95 = ordered[(len(ordered) * 95 + 99) // 100 - 1]
    median_wall_ns = statistics.median(wall_times)
    return {
        "operations": len(ordered),
        "p50_us": round(p50 / 1_000, 3),
        "p95_us": round(p95 / 1_000, 3),
        "throughput_ops_s": round(len(ordered) / (median_wall_ns / 1_000_000_000), 1),
    }


def run_benchmark(
    *, baseline: str = "HEAD", workers: int = 8, iterations: int = 2_500, rounds: int = 3,
) -> dict[str, Any]:
    if workers < 2 or workers > 64:
        raise ValueError("workers must be between 2 and 64")
    if iterations < 1 or iterations > 1_000_000:
        raise ValueError("iterations must be between 1 and 1000000")
    if rounds < 1 or rounds > 25:
        raise ValueError("rounds must be between 1 and 25")

    with tempfile.TemporaryDirectory(prefix="local-ai-cache-benchmark-") as temp:
        baseline_commit, baseline_type = _baseline_cache(baseline, Path(temp))
        results: dict[str, Any] = {}
        for mode in ("hot", "sharded"):
            samples = {"baseline": [], "working_tree": []}
            for round_index in range(rounds):
                order = (
                    (("baseline", baseline_type), ("working_tree", WorkingMemoryLRUCache))
                    if round_index % 2 == 0
                    else (("working_tree", WorkingMemoryLRUCache), ("baseline", baseline_type))
                )
                for label, cache_type in order:
                    samples[label].append(_measure(
                        cache_type,
                        mode=mode,
                        workers=workers,
                        iterations=iterations,
                        rounds=1,
                    ))
            results[mode] = {
                label: {
                    key: round(statistics.median(sample[key] for sample in rows), 3)
                    for key in rows[0]
                }
                for label, rows in samples.items()
            }
        return {
            "baseline_commit": baseline_commit,
            "python": sys.version.split()[0],
            "workers": workers,
            "iterations_per_worker_per_round": iterations,
            "rounds": rounds,
            "operation_mix": "75% get and 25% set",
            "modes": {"hot": "all workers share one key", "sharded": "each worker uses its own key"},
            "results": results,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", default="HEAD", help="Git commit-ish to compare with (default: HEAD)")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--iterations", type=int, default=2_500)
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    print(json.dumps(run_benchmark(
        baseline=args.baseline,
        workers=args.workers,
        iterations=args.iterations,
        rounds=args.rounds,
    ), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
