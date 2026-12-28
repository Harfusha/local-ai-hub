"""Opt-in synthetic exact-search probe. Run with --lines 100000 for that scale.

The temporary corpus is generated incrementally and removed on exit. This
measures the current host and default repository search settings only.
"""
from __future__ import annotations

import argparse
import json
import platform
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import psutil

# Standalone -m execution must measure this checkout, even when an older
# installed distribution exists in the active environment.
SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SOURCE_ROOT))

from local_ai_hub import repo_tools as repo_tools_module
from local_ai_hub.repo_tools import RepositoryTools


def _verify_checkout_source() -> None:
    expected = (SOURCE_ROOT / "local_ai_hub" / "repo_tools.py").resolve()
    actual = Path(repo_tools_module.__file__).resolve()
    if actual != expected:
        raise RuntimeError(f"Probe requires checkout source {expected}; loaded {actual}. "
                           "Run the probe in a fresh Python process from the checkout.")


def run_probe(lines: int = 1000, files: int = 10, match_every: int = 100,
              runs: int = 2) -> dict[str, Any]:
    if (any(type(v) is not int for v in (lines, files, match_every, runs))
            or not 1 <= files <= lines <= 100_000
            or not 1 <= match_every <= 100_000 or not 1 <= runs <= 5):
        raise ValueError("Require 1 <= files <= lines <= 100000, "
                         "1 <= match-every <= 100000, and 1 <= runs <= 5")
    _verify_checkout_source()
    process = psutil.Process()
    samples: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="hub-exact-search-probe-") as directory:
        root = Path(directory)
        start = time.perf_counter()
        # Bound memory independently of corpus size. Each file is written line
        # by line, including the final partial partition.
        tools = RepositoryTools({})
        expected_lines = expected_buckets = expected_retained = 0
        snippet_lines = max(1, tools.snippet_lines)
        index = 0
        for file_index in range(files):
            previous_bucket = None
            file_buckets = 0
            count = lines // files + (file_index < lines % files)
            with (root / f"module_{file_index:06d}.py").open("w", encoding="utf-8", newline="\n") as stream:
                for local_index in range(count):
                    is_match = index % match_every == 0
                    token = "probe_needle" if is_match else "ordinary_value"
                    stream.write(f"value_{index} = '{token}'\n")
                    if is_match:
                        expected_lines += 1
                        bucket = (max(0, local_index - snippet_lines) + 1) // snippet_lines
                        if bucket != previous_bucket:
                            file_buckets += 1
                            previous_bucket = bucket
                    index += 1
            expected_buckets += file_buckets
            expected_retained += min(file_buckets, max(1, tools.max_snippets_per_file))
        generation_ms = (time.perf_counter() - start) * 1000
        for run in range(runs):
            for query, expect_match in (("probe_needle", True), ("absent_probe_token", False)):
                rss_before = process.memory_info().rss
                start = time.perf_counter()
                try:
                    result = tools.search(str(root), query, limit=10, exact_count=True)
                except Exception as exc:
                    result = {"success": False, "error": f"{type(exc).__name__}: {exc}"}
                elapsed_ms = (time.perf_counter() - start) * 1000
                results = result.get("results", [])
                expected = (expected_lines, expected_buckets, expected_retained) if expect_match else (0, 0, 0)
                line_count, bucket_count, retained_count = expected
                correct = (result.get("success") is True
                           and isinstance(results, list) and bool(results) == expect_match
                           and result.get("count_exact") is True
                           and result.get("count_unit") == "snippet_bucket"
                           and result.get("matching_lines") == line_count
                           and result.get("total_matches") == bucket_count
                           and result.get("retained_matches") == retained_count
                           and result.get("truncated") is (retained_count < bucket_count)
                           and result.get("has_more") is (retained_count > 10)
                           and len(results) == min(10, retained_count))
                samples.append({
                    "run": run + 1, "query": query, "latency_ms": round(elapsed_ms, 3),
                    "success": result.get("success"), "correct": correct,
                    "engine": result.get("engine"), "status_code": result.get("status_code"),
                    "error": result.get("error"), "total_matches": result.get("total_matches"),
                    "matching_lines": result.get("matching_lines"), "count_unit": result.get("count_unit"),
                    "retained_matches": result.get("retained_matches"), "truncated": result.get("truncated"),
                    "has_more": result.get("has_more"), "count_exact": result.get("count_exact"),
                    "expected_matching_lines": line_count, "expected_total_matches": bucket_count,
                    "expected_retained_matches": retained_count,
                    "returned_count": len(results) if isinstance(results, list) else None,
                    "rss_before_bytes": rss_before, "rss_after_bytes": process.memory_info().rss,
                })
    return {
        "success": all(sample["correct"] for sample in samples),
        "platform": platform.platform(), "python": platform.python_version(),
        "repo_tools_source": str(Path(repo_tools_module.__file__).resolve()),
        "lines": lines, "files": files, "match_every": match_every, "runs": runs,
        "generation_ms": round(generation_ms, 3), "samples": samples,
        "limitations": [
            "Synthetic Python files in a temporary directory, without Git metadata.",
            "Default search configuration; host cache state is uncontrolled.",
            "RSS is sampled before and after each request, not peak memory.",
            "total_matches counts snippet buckets; matching_lines counts matching source lines.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lines", type=int, default=1000)
    parser.add_argument("--files", type=int, default=10)
    parser.add_argument("--match-every", type=int, default=100)
    parser.add_argument("--runs", type=int, default=2)
    args = parser.parse_args()
    try:
        report = run_probe(args.lines, args.files, args.match_every, args.runs)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))
    return 0 if report["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
