"""Performance Regression Quality Gate for Local AI Hub (HUB-109).

Executes controlled benchmarks for core CPU/database algorithms:
- Exact search latency
- Search fusion candidate deduplication (HUB-083/084)
- Evidence interval merging (HUB-085/088)
- Source outline AST extraction (HUB-089/090)
- Idle RAG inventory digest bypass (HUB-091)
- Content hash SQLite index verification (HUB-082)

Measures p50, p95, and asserts results against regression ceilings defined in
docs/PERFORMANCE_REGRESSION_BUDGET.md.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from local_ai_hub.evidence_merge import merge_overlapping_line_ranges
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.search_fusion import fuse_search_candidates
from local_ai_hub.source_outline import ast_outline


BUDGETS_MS: dict[str, float] = {
    "search_fusion_p50": 50.0,
    "search_fusion_p95": 80.0,
    "evidence_merge_p50": 10.0,
    "evidence_merge_p95": 20.0,
    "source_outline_p50": 30.0,
    "source_outline_p95": 50.0,
    "idle_rag_step_p50": 10.0,
    "idle_rag_step_p95": 20.0,
    "hash_index_lookup_p50": 10.0,
    "hash_index_lookup_p95": 20.0,
}


def _run_search_fusion(iterations: int = 5) -> list[float]:
    times: list[float] = []
    l1 = [{"path": f"src/file_{i}.py", "line": i, "relevance": 0.9} for i in range(500)]
    l2 = [{"path": f"src/file_{i}.py", "line": i, "relevance": 0.8} for i in range(250, 750)]
    for _ in range(iterations):
        t0 = time.perf_counter()
        res = fuse_search_candidates(l1, l2)
        t1 = time.perf_counter()
        if not res:
            raise RuntimeError("search fusion returned empty results")
        times.append((t1 - t0) * 1000.0)
    return times


def _run_evidence_merge(iterations: int = 5) -> list[float]:
    times: list[float] = []
    intervals = [(i, i + 5) for i in range(1, 1000, 3)]
    for _ in range(iterations):
        t0 = time.perf_counter()
        res = merge_overlapping_line_ranges(intervals)
        t1 = time.perf_counter()
        if not res:
            raise RuntimeError("evidence merge returned empty results")
        times.append((t1 - t0) * 1000.0)
    return times


def _run_source_outline(iterations: int = 5) -> list[float]:
    times: list[float] = []
    target = Path("src/local_ai_hub/agent_identity.py")
    if not target.exists():
        raise FileNotFoundError(f"target file not found: {target}")
    for _ in range(iterations):
        t0 = time.perf_counter()
        res = ast_outline(".", str(target))
        t1 = time.perf_counter()
        if res.get("success") is not True:
            raise RuntimeError(f"ast_outline failed: {res.get('error')}")
        times.append((t1 - t0) * 1000.0)
    return times


def _run_idle_rag_step(iterations: int = 5) -> list[float]:
    import tempfile
    td = tempfile.TemporaryDirectory()
    db_path = Path(td.name) / "test.db"
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    with con:
        con.execute(
            "CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, "
            "needs_hash INTEGER, rag_hash TEXT, last_accessed_at REAL, size INTEGER, updated_at REAL, centrality_score REAL DEFAULT 0)"
        )
        con.execute("CREATE TABLE file_refs_revision(root TEXT PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 0)")
        con.execute("CREATE TABLE projects(root TEXT, phase TEXT, status TEXT, updated_at REAL)")
        con.executemany(
            "INSERT INTO file_refs(root,path,content_hash,needs_hash,rag_hash,last_accessed_at,size,updated_at) VALUES('repo', ?, 'hash', 0, 'hash', 0, 10, 0)",
            [(f"file_{i}.py",) for i in range(1000)],
        )
        con.execute("INSERT INTO file_refs_revision VALUES('repo', 1)")
        con.execute("INSERT INTO projects VALUES('repo', 'rag', 'running', 0)")
    con.close()

    def get_con():
        c = sqlite3.connect(db_path)
        c.row_factory = sqlite3.Row
        return c

    class MockRag:
        def indexed_paths(self, workspace: str, paths: list[str]) -> set[str]:
            return set(paths)

        def prune_missing(self, root: str, workspace: str, all_paths: list[str]) -> int:
            return 0

    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock = threading.RLock()
    pre._stats_lock = threading.RLock()
    pre._stats = {}
    pre._rag_inventory_digests = {}
    pre._connect = get_con
    pre._yield = lambda: False
    pre.cfg = {"rag_idle_audit_cadence_seconds": 300.0}
    pre.deterministic = None
    pre.rag = MockRag()
    pre._set_project = lambda r, **kwargs: None

    # Warmup / initial baseline populate
    pre._step_rag({"root": "repo", "workspace": "ws"})

    times: list[float] = []
    try:
        for _ in range(iterations):
            t0 = time.perf_counter()
            ok = pre._step_rag({"root": "repo", "workspace": "ws"})
            t1 = time.perf_counter()
            if not ok:
                raise RuntimeError("idle _step_rag failed")
            times.append((t1 - t0) * 1000.0)
    finally:
        td.cleanup()
    return times


def _run_hash_index_lookup(iterations: int = 5) -> list[float]:
    times: list[float] = []
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    with con:
        con.execute("CREATE TABLE source_index(root TEXT, path TEXT, content_hash TEXT, text TEXT)")
        con.execute("CREATE INDEX idx_source_index_hash ON source_index(content_hash)")
        con.executemany(
            "INSERT INTO source_index VALUES('repo', ?, ?, 'sample text')",
            [(f"file_{i}.py", f"hash_{i % 50}") for i in range(5000)],
        )

    for _ in range(iterations):
        t0 = time.perf_counter()
        rows = con.execute(
            "SELECT path FROM source_index WHERE content_hash IN ('hash_1', 'hash_2', 'hash_3')"
        ).fetchall()
        t1 = time.perf_counter()
        if not rows:
            raise RuntimeError("hash index query returned no rows")
        times.append((t1 - t0) * 1000.0)
    return times


def _percentiles(samples: list[float]) -> tuple[float, float]:
    sorted_s = sorted(samples)
    p50 = sorted_s[len(sorted_s) // 2]
    p95_idx = min(len(sorted_s) - 1, int(len(sorted_s) * 0.95))
    p95 = sorted_s[p95_idx]
    return p50, p95


def run_all(iterations: int = 7) -> dict[str, Any]:
    suite = {
        "search_fusion": _run_search_fusion(iterations),
        "evidence_merge": _run_evidence_merge(iterations),
        "source_outline": _run_source_outline(iterations),
        "idle_rag_step": _run_idle_rag_step(iterations),
        "hash_index_lookup": _run_hash_index_lookup(iterations),
    }

    results: dict[str, Any] = {}
    violations: list[str] = []

    for name, samples in suite.items():
        p50, p95 = _percentiles(samples)
        b_p50 = BUDGETS_MS[f"{name}_p50"]
        b_p95 = BUDGETS_MS[f"{name}_p95"]

        results[f"{name}_p50_ms"] = round(p50, 3)
        results[f"{name}_p95_ms"] = round(p95, 3)
        results[f"{name}_budget_p50_ms"] = b_p50
        results[f"{name}_budget_p95_ms"] = b_p95
        results[f"{name}_passed"] = p50 <= b_p50 and p95 <= b_p95

        if p50 > b_p50:
            violations.append(f"{name} p50={p50:.2f}ms exceeds budget {b_p50:.2f}ms")
        if p95 > b_p95:
            violations.append(f"{name} p95={p95:.2f}ms exceeds budget {b_p95:.2f}ms")

    try:
        revision = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True,
            check=True, timeout=3,
        ).stdout.strip()
    except (OSError, ValueError, subprocess.SubprocessError):
        revision = None
    return {
        "scope": "synthetic_microbench_only",
        "repository_workload": "NOT_RUN",
        "model_pipeline": "NOT_RUN",
        "environment": {
            "git_head_sha": revision,
            "platform": platform.platform(),
            "python": sys.version.split()[0],
            "cpu_count": os.cpu_count(),
        },
        "success": len(violations) == 0,
        "iterations": iterations,
        "metrics": results,
        "violations": violations,
    }



def summarize_repository_measurement(
    benchmark: dict[str, Any], before: dict[str, object], after: dict[str, object]
) -> dict[str, Any]:
    """Summarize first and repeated requests independently of observed cache state."""
    issues: list[str] = []
    if before != after:
        issues.append("client_candidate_changed")
    rows = benchmark.get("cases")
    if not isinstance(rows, list) or not rows:
        issues.append("no_cases")
        rows = []
    first: list[float] = []
    repeated: list[float] = []
    cache_misses: list[float] = []
    cache_hits: list[float] = []
    cache_unknown: list[float] = []
    for row in rows:
        case_id = str(row.get("case_id", "unknown"))
        if (row.get("search_mode") != "lexical" or row.get("result_source") != "lexical"
                or row.get("success") is not True
                or row.get("degraded") is True
                or (isinstance(row.get("reranker"), dict) and row["reranker"].get("used") is True)):
            issues.append(f"{case_id}: incomplete_or_degraded_response")
        quality = row.get("quality")
        if not isinstance(quality, dict) or not (
            (isinstance(quality.get("recall_at_k"), (int, float)) and quality["recall_at_k"] > 0)
            or quality.get("negative_correct") is True
        ):
            issues.append(f"{case_id}: quality_unverified")
        samples = row.get("samples")
        if not isinstance(samples, list) or len(samples) < 2:
            issues.append(f"{case_id}: repeated_requests_required")
            continue
        for index, sample in enumerate(samples):
            if not isinstance(sample, dict):
                issues.append(f"{case_id}: invalid_sample")
                continue
            if (sample.get("reranker_used") is True or
                    (isinstance(sample.get("reranker"), dict) and sample["reranker"].get("used") is True)):
                issues.append(f"{case_id}: incomplete_or_degraded_response")
            latency = sample.get("latency_ms")
            if (sample.get("success") is not True or sample.get("http_status") != 200
                    or type(latency) not in (int, float) or not 0 <= latency < float("inf")):
                issues.append(f"{case_id}: invalid_sample")
                continue
            quality = sample.get("quality")
            quality_ok = isinstance(quality, dict) and (
                (type(quality.get("recall_at_k")) in (int, float) and quality["recall_at_k"] > 0)
                or quality.get("negative_correct") is True
            )
            if (sample.get("result_source") != "lexical" or sample.get("degraded") is True
                    or sample.get("truncated") is True or sample.get("read_errors") not in (None, 0)
                    or not quality_ok):
                issues.append(f"{case_id}: incomplete_or_degraded_sample")
                continue
            (first if index == 0 else repeated).append(float(latency))
            if sample.get("cache_hit") is False:
                cache_misses.append(float(latency))
            elif sample.get("cache_hit") is True:
                cache_hits.append(float(latency))
            else:
                cache_unknown.append(float(latency))

    def timing(samples: list[float]) -> dict[str, Any]:
        p50, p95 = _percentiles(samples) if samples else (None, None)
        return {"count": len(samples), "p50_ms": p50, "p95_ms": p95}

    return {
        "scope": "live_loopback_lexical_search",
        "status": "measured" if not issues else "incomplete",
        "acceptance": "unverified",
        "client_candidate": before,
        "client_candidate_unchanged": before == after,
        "server_candidate": "unverified",
        "cache_conditions": "first and repeated requests; application cache and filesystem warmth uncontrolled",
        "coverage_scope": "returned lexical pages; complete repository match counts are not required",
        "model_pipeline": "NOT_RUN",
        "first_request": timing(first),
        "repeated_requests": timing(repeated),
        "observed_cache": {"miss": timing(cache_misses), "hit": timing(cache_hits), "unknown": timing(cache_unknown)},
        "issues": issues,
        "benchmark": benchmark,
    }


def run_repository_measurement(root: Path, repeats: int, case_ids: list[str] | None = None) -> dict[str, Any]:
    """Opt-in real repository measurement against an already-running local Hub."""
    if type(repeats) is not int or not 2 <= repeats <= 20:
        raise ValueError("repository repeats must be between 2 and 20")
    if __package__:
        from .benchmark_live_search import load_cases, run
        from .release_check import candidate_identity
    else:
        from benchmark_live_search import load_cases, run
        from release_check import candidate_identity
    root = root.resolve(strict=True)
    cases = load_cases()
    selected = set(case_ids or ["exact-repo-search", "exact-page-symbol", "exact-rag-preprocess"])
    cases = [case for case in cases if case["id"] in selected]
    if len(cases) != len(selected):
        raise ValueError("unknown repository benchmark case")
    before = candidate_identity(root)
    benchmark = run(root=root, modes=("lexical",), repeats=repeats, cases=cases)
    after = candidate_identity(root)
    report = summarize_repository_measurement(benchmark, before, after)
    rows = benchmark.get("cases", [])
    ids = [row.get("case_id") for row in rows]
    if (len(ids) != len(selected) or set(ids) != selected
            or any(len(row.get("samples", [])) != repeats for row in rows)):
        report["issues"].append("requested_cases_or_repeats_missing")
        report["status"] = "incomplete"
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Local AI Hub Performance Quality Gate")
    parser.add_argument("--iterations", type=int, default=7, help="Samples per benchmark")
    parser.add_argument("--output", type=str, default="", help="JSON report output path")
    parser.add_argument("--repository-root", type=Path, help="Opt in to live lexical HTTP measurement on this Git checkout")
    parser.add_argument("--repository-repeats", type=int, default=3, help="Live requests per case (2–20)")
    parser.add_argument("--repository-case", action="append", dest="repository_cases", help="Live benchmark case ID; repeat to select")
    args = parser.parse_args()

    report = run_all(iterations=args.iterations)
    if args.repository_root is not None:
        try:
            repository = run_repository_measurement(args.repository_root, args.repository_repeats, args.repository_cases)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            repository = {"status": "incomplete", "acceptance": "unverified", "error": type(exc).__name__}
        report["scope"] = "synthetic_microbench_and_live_lexical"
        report["repository_measurement"] = repository
        report["repository_workload"] = repository["status"]
        if repository["status"] != "measured":
            report["success"] = False
            report["violations"].append("Live repository measurement incomplete")
    elif args.repository_cases:
        parser.error("--repository-case requires --repository-root")

    print("=" * 60)
    print("Local AI Hub Performance Quality Gate (HUB-109)")
    print("=" * 60)
    for k, v in report["metrics"].items():
        print(f"  {k:30s}: {v}")

    if report["violations"]:
        print("\nREGRESSION FAILURES:")
        for v in report["violations"]:
            print(f"  [FAIL] {v}")
    else:
        print("\nSYNTHETIC MICROBENCH BUDGETS SATISFIED")
    if args.repository_root is not None:
        print(f"Live lexical repository measurement: {report['repository_workload']} (acceptance unverified)")
    print("Model pipeline: NOT_RUN")

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nReport written to {args.output}")

    return 0 if report["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
