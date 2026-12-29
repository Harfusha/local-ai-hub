"""Synthetic or historical Git-context transport estimates; no cloud calls."""
from __future__ import annotations

import argparse
import codecs
import json
import os
import subprocess
import sys
import tempfile
import time
from statistics import median
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from local_ai_hub.change_snapshot_sessions import DATABASE_NAME, create_schema  # noqa: E402
from local_ai_hub.change_patch_batch import PatchBatchReader, patch_arguments  # noqa: E402
from local_ai_hub import split_changes as split_changes_module  # noqa: E402
from local_ai_hub import cache as cache_module  # noqa: E402
from local_ai_hub.cache import SQLiteCache  # noqa: E402
from local_ai_hub.services import ServiceRepositoryMixin  # noqa: E402
from local_ai_hub.split_changes import run_split_changes  # noqa: E402
from local_ai_hub.change_plan_projection import project_change_plan  # noqa: E402
from local_ai_hub.change_commit_sequence import suggest_sequence  # noqa: E402
from local_ai_hub.token_accounting import tool_request_tokens, tool_response_tokens  # noqa: E402
from local_ai_hub.process_utils import clean_git_env, run_hidden  # noqa: E402

_MAX_HISTORY_PATHS = 10000
_MAX_HISTORY_DIFF_BYTES = 64 * 1024 * 1024
_MAX_RAW_RESPONSE_PAGE_BYTES = 1024 * 1024
_MAX_RAW_PATH_BATCH_BYTES = 12000
_MAX_RAW_PATH_BATCH_COUNT = 64


def _peak_rss_bytes() -> int | None:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class _MemoryCounters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

        try:
            counters = _MemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            process = kernel32.GetCurrentProcess()
            get_info = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
            get_info.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MemoryCounters), wintypes.DWORD]
            get_info.restype = wintypes.BOOL
            if get_info(process, ctypes.byref(counters), counters.cb):
                return int(counters.PeakWorkingSetSize)
        except (AttributeError, OSError):
            pass
        return None
    try:
        import resource
    except ImportError:
        return None
    peak = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    return peak if sys.platform == "darwin" else peak * 1024


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 3)


def _measure_patch_batch_reads(paths: list[str], git: Any) -> dict[str, Any]:
    if not 1 <= len(paths) <= 128:
        return {"available": False, "path_count": len(paths), "reason": "bounded_to_128_paths"}

    individual_ms = []
    batched_ms = []
    individual_calls = []
    batched_calls = []
    batch_reads = []
    expected: dict[str, bytes] = {}
    actual: dict[str, bytes] = {}
    for _ in range(2):
        calls = 0

        def counted_git(*args: str) -> bytes:
            nonlocal calls
            calls += 1
            return git(*args)

        started = time.perf_counter()
        expected = {path: counted_git(*patch_arguments([path], staged=False)) for path in paths}
        individual_ms.append(_elapsed_ms(started))
        individual_calls.append(calls)

        calls = 0
        reader = PatchBatchReader(counted_git, paths, staged=False)
        started = time.perf_counter()
        actual = {path: reader.read(path) for path in paths}
        batched_ms.append(_elapsed_ms(started))
        batched_calls.append(calls)
        batch_reads.append(reader.batch_reads)
        if actual != expected:
            raise RuntimeError("Batched and individual Git patch reads differ")

    return {
        "available": True,
        "path_count": len(paths),
        "repetitions": len(individual_ms),
        "patch_bytes": sum(map(len, expected.values())),
        "identical_patch_bytes": True,
        "individual": {
            "median_ms": round(median(individual_ms), 3),
            "samples_ms": individual_ms,
            "git_calls_per_run": max(individual_calls),
        },
        "batched": {
            "median_ms": round(median(batched_ms), 3),
            "samples_ms": batched_ms,
            "git_calls_per_run": max(batched_calls),
            "successful_batches_per_run": max(batch_reads),
        },
    }


class _Cache:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.get_calls = 0
        self.hits = 0
        self.set_calls = 0
        self._keys: set[str] = set()
        self.database_operations = 0
        self.cache = self._tracked(lambda: SQLiteCache(path, "gci-benchmark", ttl_seconds=3600, max_entries=4096))

    def _count_sql(self, _sql: str) -> None:
        self.database_operations += 1

    def _tracked(self, operation: Any) -> Any:
        connect = cache_module.connect_sqlite

        def connect_traced(*args: Any, **kwargs: Any) -> Any:
            connection = connect(*args, **kwargs)
            connection.set_trace_callback(self._count_sql)
            return connection

        with patch.object(cache_module, "connect_sqlite", connect_traced):
            return operation()

    def get(self, key: str) -> Any:
        self.get_calls += 1
        value = self._tracked(lambda: self.cache.get(key))
        self.hits += value is not None
        return value

    def set(self, key: str, value: Any) -> None:
        self.set_calls += 1
        self._keys.add(key)
        self._tracked(lambda: self.cache.set(key, value))

    def report(self) -> dict[str, int | str]:
        size_bytes = sum(
            candidate.stat().st_size for candidate in (
                self.path, Path(str(self.path) + "-wal"), Path(str(self.path) + "-shm"),
            ) if candidate.is_file()
        )
        return {
            "backend": "sqlite_l2", "get_calls": self.get_calls,
            "hits": self.hits, "misses": self.get_calls - self.hits,
            "set_calls": self.set_calls, "entries": len(self._keys),
            "size_bytes": size_bytes, "database_operations": self.database_operations,
        }


def measure(root: Path, *, files: int = 12, lines: int = 120) -> dict[str, Any]:
    # shortcut: Benchmark fixtures cap at 2,048 paths and 250 lines; raise when representative measurements require more.
    if not 2 <= files <= 2048 or not 10 <= lines <= 250:
        raise ValueError("Fixture bounds: files 2–2048, lines 10–250")
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        raise ValueError("Synthetic benchmark fixture root must be empty")
    cache = None
    engine = SimpleNamespace(_root=lambda value: value, git_status_timeout=10, _change_summary_cache=None)
    hooks = root / ".git" / "hub-bench-no-hooks"
    git_subprocesses = 0
    measuring = False

    def git(*args: str) -> bytes:
        nonlocal git_subprocesses
        if measuring:
            git_subprocesses += 1
        return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                                        "-c", "commit.gpgsign=false", "-c", f"core.hooksPath={hooks}", *args],
                                       cwd=root, stderr=subprocess.DEVNULL)

    def observe_git_call() -> None:
        nonlocal git_subprocesses
        if measuring:
            git_subprocesses += 1

    observation_ms: list[float] = []
    raw_diff_ms: list[float] = []
    compact_page_ms: list[float] = []
    phase_ms = {"atom_analysis_ms": 0.0, "grouping_ms": 0.0, "dependency_graph_ms": 0.0}
    tool_requests = {"raw": 0, "compact": 0}
    snapshot_continuations: list[int] = []

    def timed(name: str, function: Any) -> Any:
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            phase_started = time.perf_counter()
            try:
                return function(*args, **kwargs)
            finally:
                phase_ms[name] += _elapsed_ms(phase_started)
        return wrapped

    def request_tokens(mode: str, tool: str, payload: dict[str, Any]) -> int:
        tool_requests[mode] += 1
        return tool_request_tokens(tool, payload)

    def observe_engine(requested_root: str, paths: list[str] | None, **options: Any) -> dict[str, Any]:
        with (patch.object(split_changes_module, "inspect_change_atoms",
                           timed("atom_analysis_ms", split_changes_module.inspect_change_atoms)),
              patch.object(split_changes_module, "_group", timed("grouping_ms", split_changes_module._group)),
              patch.object(split_changes_module, "annotate_dependencies",
                           timed("dependency_graph_ms", split_changes_module.annotate_dependencies))):
            return run_split_changes(engine, requested_root, paths, path_type=Path,
                                     subprocess_module=subprocess, hidden_run_kwargs_fn=lambda: {},
                                     git_call_observer=observe_git_call, **options)

    engine.split_changes = observe_engine
    git("init")
    service = object.__new__(ServiceRepositoryMixin)
    state_dir = root / ".git" / "hub-change-benchmark-state"
    state_dir.mkdir(parents=True, exist_ok=True)
    create_schema(state_dir / DATABASE_NAME)
    service.config = {"server": {"state_dir": str(state_dir)}}
    service.deterministic = engine

    def plan(*, include_detail_pages: bool) -> tuple[dict[str, Any], int]:
        started = time.perf_counter()
        cost = 0
        accounting_ms = 0.0

        def summary(**kwargs: Any) -> dict[str, Any]:
            nonlocal cost, accounting_ms
            page = service.split_changes(str(root), mode="summary", limit=8, **kwargs)
            accounting_started = time.perf_counter()
            cost += request_tokens("compact", "local_ai_repo", {
                "action": "split_changes", "root": str(root), "mode": "summary", "limit": 8, **kwargs,
            }) + tool_response_tokens(page)
            accounting_ms += _elapsed_ms(accounting_started)
            return page

        result = summary()
        continuations = 0
        while result.get("continuation_token"):
            continuations += 1
            if continuations > 4096:
                raise RuntimeError("Snapshot session exceeded the continuation bound")
            result = summary(continuation_token=result["continuation_token"])
        observation_ms.append(_elapsed_ms(started))
        if result.get("success") is not True or result.get("git_visible_observation_complete") is not True:
            raise RuntimeError("Incomplete fixture observation: " + repr({
                key: result.get(key) for key in (
                    "error", "continuation_state", "continuation_sequence", "restart_required",
                    "stale_reason", "git_visible_observation_complete", "inventory_file_count", "cluster_count",
                )
            }) + f"; continuations={continuations}; returned_clusters={len(result.get('clusters', []))}")
        snapshot_continuations.append(continuations)
        cluster_count = int(result.get("cluster_count", len(result.get("clusters", []))))
        clusters = list(result.get("clusters", []))
        offset = len(clusters)
        while include_detail_pages and offset < cluster_count:
            page = summary(expected_revision=result["observed_change_set_id"], offset=offset)
            if page.get("success") is not True or not page.get("clusters"):
                raise RuntimeError("Snapshot session page was incomplete")
            clusters.extend(page["clusters"])
            offset += len(page["clusters"])
        if include_detail_pages and len(clusters) != cluster_count:
            raise RuntimeError("Snapshot session projection did not return every changed path")
        result["clusters"] = clusters
        result["cluster_count"] = cluster_count
        if result.get("baseline_stored") is not True:
            raise RuntimeError("Complete fixture observation did not retain a delta baseline")
        compact_page_ms.append(round(accounting_ms, 3))
        return result, cost

    def delta_pages(previous: str, current: str) -> list[dict[str, Any]]:
        pages = []
        page = service.split_changes(
            str(root), mode="delta", expected_revision=previous,
            current_observed_change_set_id=current, limit=8, offset=0,
        )
        pages.append(page)
        while page.get("has_more"):
            page = service.split_changes(
                str(root), mode="delta", expected_revision=previous,
                current_observed_change_set_id=current,
                continuation_revision=page.get("continuation_revision"),
                limit=8, offset=int(page.get("next_offset", 0)),
            )
            pages.append(page)
        if any(item.get("success") is not True for item in pages):
            failures = [{key: item.get(key) for key in (
                "error", "restart_required", "changed_group_count", "updated_group_count",
                "previous_observed_change_set_id", "continuation_revision",
            )} for item in pages if item.get("success") is not True]
            raise RuntimeError("Fixture delta unavailable: " + repr(failures[:3]))
        return pages

    def write_file(index: int, version: int) -> None:
        # Multiple changed lines in distinct components model a broad edit.
        path = root / f"component_{index:02d}.txt"
        path.write_text("".join(f"component {index:02d} line {line:03d}: value {version:02d} synthetic payload\n"
                                for line in range(lines)), encoding="utf-8")

    cache = _Cache(root / ".git" / "hub-change-benchmark.sqlite3")
    engine._change_summary_cache = cache
    hooks.mkdir()
    for index in range(files):
        write_file(index, 0)
    git("add", "--", ".")
    git("commit", "-m", "fixture")
    for index in range(files):
        write_file(index, 1)
    patch_batch_read_benchmark = _measure_patch_batch_reads(
        [f"component_{index:02d}.txt" for index in range(files)], git,
    )
    measuring = True
    started = time.perf_counter()
    cpu_started = time.process_time()
    first, initial_compact = plan(include_detail_pages=True)
    previous = first["observed_change_set_id"]
    warm_cache_hits_before = cache.hits
    warm_delta_started = time.perf_counter()
    warm_delta_pages = delta_pages(previous, previous)
    warm_delta = warm_delta_pages[0]
    warm_delta_ms = _elapsed_ms(warm_delta_started)
    if warm_delta.get("success") is not True or warm_delta.get("changed_group_count") != 0:
        raise RuntimeError("Unchanged warm-cache delta unavailable: " + repr({
            key: warm_delta.get(key) for key in ("success", "error", "changed_group_count", "updated_group_count")
        }))
    warm_cache_hits = cache.hits - warm_cache_hits_before

    def raw_cost() -> int:
        raw_started = time.perf_counter()
        diff = git("diff", "--no-ext-diff", "--no-textconv", "--no-color", "--").decode("utf-8")
        raw_diff_ms.append(_elapsed_ms(raw_started))
        return request_tokens("raw", "git_diff", {"root": str(root)}) + tool_response_tokens({"diff": diff})

    initial_raw = raw_cost()
    write_file(0, 2)
    # Pin the current revision before querying the delta. Its initial summary
    # and continuation exchanges also cross the transport boundary.
    second, refresh_cost = plan(include_detail_pages=False)
    second_raw = raw_cost()
    delta_started = time.perf_counter()
    delta_responses = delta_pages(previous, second["observed_change_set_id"])
    delta_ms = _elapsed_ms(delta_started)
    delta = delta_responses[0]
    if delta.get("changed_group_count") == 0:
        raise RuntimeError("Fixture delta unavailable")
    delta_cost = sum(
        request_tokens("compact", "local_ai_repo", {
            "action": "split_changes", "root": str(root), "mode": "delta",
            "expected_revision": previous, "current_observed_change_set_id": second["observed_change_set_id"],
            "limit": 8, "offset": int(delta_responses[index - 1]["next_offset"]) if index else 0,
            **({"continuation_revision": delta_responses[index - 1]["continuation_revision"]} if index else {}),
        }) + tool_response_tokens(page)
        for index, page in enumerate(delta_responses)
    )
    # Include one explicit raw targeted inspection in the compact scenario;
    # actual review may require every changed path and cannot be assumed away.
    targeted_started = time.perf_counter()
    targeted = git("diff", "--no-ext-diff", "--no-textconv", "--no-color", "--", "component_00.txt").decode("utf-8")
    targeted_raw_ms = _elapsed_ms(targeted_started)
    targeted_cost = request_tokens("compact", "git_diff", {"root": str(root), "path": "component_00.txt"})
    targeted_cost += tool_response_tokens({"diff": targeted})
    git("add", "--", ".")
    commit_plan_ms = None
    if files > 16:
        sequence = {
            "success": False, "error": "Dependency order unavailable or exceeds sequence step budget",
            "sequence": [], "selected_paths": [], "commit_ready": False,
        }
        staged_observation_ms = None
    else:
        staged_started = time.perf_counter()
        staged_plan = observe_engine(str(root), None)
        staged_observation_ms = _elapsed_ms(staged_started)
        commit_plan_started = time.perf_counter()
        sequence = suggest_sequence(staged_plan, staged_plan.get("observed_change_set_id"))
        commit_plan_ms = _elapsed_ms(commit_plan_started)
    raw_total = initial_raw + second_raw
    compact_total = initial_compact + refresh_cost + delta_cost + targeted_cost
    return {
        "fixture": {"files": files, "lines_per_file": lines},
        "observed_files": second["inventory_file_count"],
        "estimated_tokens": {"raw_initial": initial_raw, "raw_repeat": second_raw, "compact_initial": initial_compact,
                             "summary_refresh": refresh_cost, "delta_repeat": delta_cost, "targeted_raw_followup": targeted_cost,
                             "raw_total": raw_total, "compact_scenario_total": compact_total},
        "estimated_net_difference": raw_total - compact_total,
        "changed_groups": delta["changed_group_count"],
        "unchanged_content_groups": delta["unchanged_content_group_count"],
        "method": "Hub compact JSON byte-based token estimator, request and response payloads included",
        "limitations": "Synthetic transport estimate only; no provider tokenizer, protocol envelopes, task accuracy, inference cost, actual billed tokens or review completeness measured.",
        "git_subprocesses": git_subprocesses,
        "tool_requests": dict(tool_requests),
        "cache": cache.report(),
        "database_operations": cache.database_operations,
        "local_inference_calls": 0,
        "desktop_responsiveness_ms": None,
        "patch_batch_read_benchmark": patch_batch_read_benchmark,
        "commit_sequence": {
            "success": sequence.get("success") is True,
            "error": sequence.get("error"),
            "steps": len(sequence.get("sequence", [])),
            "selected_paths": len(sequence.get("selected_paths", [])),
            "commit_ready": sequence.get("commit_ready") is True,
        },
        "performance": {
            "observation_initial_ms": observation_ms[0], "observation_repeat_ms": observation_ms[1],
            "staged_observation_ms": staged_observation_ms,
            "warm_delta_ms": warm_delta_ms, "warm_cache_hits": warm_cache_hits,
            "raw_diff_initial_ms": raw_diff_ms[0], "raw_diff_repeat_ms": raw_diff_ms[1],
            "compact_initial_ms": compact_page_ms[0], "compact_refresh_ms": compact_page_ms[1],
            "delta_ms": delta_ms,
            "commit_plan_ms": commit_plan_ms,
            "snapshot_continuations": max(snapshot_continuations, default=0),
            "targeted_raw_followup_ms": targeted_raw_ms, "total_ms": _elapsed_ms(started),
            **{key: round(value, 3) for key, value in phase_ms.items()},
            "process_cpu_ms": round((time.process_time() - cpu_started) * 1000, 3),
            "peak_memory_bytes": _peak_rss_bytes(),
        },
    }


def measure_history(root: Path, base: str, head: str) -> dict[str, Any]:
    """Measure a real committed range without modifying a worktree or invoking a model."""
    with tempfile.TemporaryDirectory(prefix="hub-change-history-cache-") as cache_dir:
        return _measure_history(root, base, head, Path(cache_dir) / "hub-change-benchmark.sqlite3")


def _measure_history(root: Path, base: str, head: str, cache_path: Path) -> dict[str, Any]:
    started = time.perf_counter()
    cpu_started = time.process_time()
    root = root.resolve(strict=True)
    cache = _Cache(cache_path)
    engine = SimpleNamespace(_root=lambda value: value, git_status_timeout=20, _change_summary_cache=cache)
    git_subprocesses = 0
    phase_ms = {"atom_analysis_ms": 0.0, "grouping_ms": 0.0, "dependency_graph_ms": 0.0}
    tool_requests = {"raw": 0, "compact": 0}

    def timed(name: str, function: Any) -> Any:
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            phase_started = time.perf_counter()
            try:
                return function(*args, **kwargs)
            finally:
                phase_ms[name] += _elapsed_ms(phase_started)
        return wrapped

    def observe_git_call() -> None:
        nonlocal git_subprocesses
        git_subprocesses += 1

    observation_started = time.perf_counter()
    with (patch.object(split_changes_module, "inspect_change_atoms",
                       timed("atom_analysis_ms", split_changes_module.inspect_change_atoms)),
          patch.object(split_changes_module, "_group", timed("grouping_ms", split_changes_module._group)),
          patch.object(split_changes_module, "annotate_dependencies",
                       timed("dependency_graph_ms", split_changes_module.annotate_dependencies))):
        result = run_split_changes(engine, str(root), None, path_type=Path,
                                   subprocess_module=subprocess, hidden_run_kwargs_fn=lambda: {}, base=base, head=head,
                                   git_call_observer=observe_git_call)
    observation_ms = _elapsed_ms(observation_started)
    if result.get("success") is not True:
        raise ValueError("Cannot observe requested committed range")
    comparison = result["comparison"]
    revisions = [comparison["base"], comparison["head"]]

    def git(*args: str) -> bytes:
        nonlocal git_subprocesses
        git_subprocesses += 1
        cp = run_hidden(["git", "--no-pager", "-c", "core.fsmonitor=false", *args], cwd=str(root),
                        env=clean_git_env(extra_env={"GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1",
                                                     "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"}),
                        stdin=subprocess.DEVNULL, capture_output=True, check=False,
                        timeout=20, max_output_bytes=4 * 1024 * 1024)
        if cp.returncode or getattr(cp, "stdout_truncated", False) or getattr(cp, "stderr_truncated", False):
            raise ValueError("Historical Git comparison exceeded bounds or failed")
        return cp.stdout

    flags = ("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-submodules=none")
    inventory_started = time.perf_counter()
    raw_paths = git(*flags, "--name-only", "-z", *revisions, "--")
    inventory_ms = _elapsed_ms(inventory_started)
    expected_paths = sorted(os.fsdecode(path) for path in raw_paths.split(b"\0") if path)
    if len(expected_paths) > _MAX_HISTORY_PATHS:
        raise ValueError("Historical Git comparison exceeds the 10000-path benchmark limit")
    expected = set(expected_paths)
    observed = {path for group in result["clusters"] for path in group["files"]}
    if observed != expected:
        raise ValueError("Historical plan inventory disagrees with independent Git path inventory")
    if len(result["clusters"]) > _MAX_HISTORY_PATHS:
        raise ValueError("Historical group count exceeds the 10000-group benchmark limit")

    raw_cost = 0
    raw_diff_bytes = 0
    raw_diff_batches = 0
    raw_response_pages = 0

    def measure_raw_batch(paths: list[str], output: Path) -> None:
        nonlocal raw_cost, raw_diff_bytes, raw_diff_batches, raw_response_pages
        output.unlink(missing_ok=True)
        git("--literal-pathspecs", *flags, "--binary", "--full-index", "--no-color",
            "--output=" + str(output), *revisions, "--", *paths)
        if not output.is_file():
            raise ValueError("Historical Git comparison did not write a patch batch")
        size = output.stat().st_size
        if raw_diff_bytes + size > _MAX_HISTORY_DIFF_BYTES:
            raise ValueError("Historical Git comparison exceeds the 64 MiB benchmark diff limit")
        raw_diff_bytes += size
        raw_diff_batches += 1
        request = {"root": str(root), "rev1": revisions[0], "rev2": revisions[1], "paths": paths}
        tool_requests["raw"] += 1
        raw_cost += tool_request_tokens("git_diff", request)
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        with output.open("rb") as stream:
            while block := stream.read(_MAX_RAW_RESPONSE_PAGE_BYTES):
                text = decoder.decode(block)
                raw_cost += tool_response_tokens({"diff": text})
                raw_response_pages += 1
            tail = decoder.decode(b"", final=True)
            if tail:
                raw_cost += tool_response_tokens({"diff": tail})
                raw_response_pages += 1

    raw_started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="hub-change-history-benchmark-") as tmp:
        output = Path(tmp) / "patch.diff"
        batches: list[list[str]] = []
        current: list[str] = []
        current_bytes = 0
        for path in expected_paths:
            path_bytes = len(os.fsencode(path)) + 1
            if path_bytes > _MAX_RAW_PATH_BATCH_BYTES:
                raise ValueError("Historical Git path exceeds the 12000-byte benchmark argument limit")
            if current and (current_bytes + path_bytes > _MAX_RAW_PATH_BATCH_BYTES
                            or len(current) >= _MAX_RAW_PATH_BATCH_COUNT):
                batches.append(current)
                current, current_bytes = [], 0
            current.append(path)
            current_bytes += path_bytes
        if current:
            batches.append(current)
        if not batches:
            batches.append([])
        for batch in batches:
            measure_raw_batch(batch, output)
    raw_diff_ms = _elapsed_ms(raw_started)

    compact_started = time.perf_counter()
    compact_cost = 0
    visible_paths = set()
    omitted_paths = 0
    for offset in range(0, max(1, result["cluster_count"]), 8):
        page = project_change_plan(result, mode="summary", limit=8, offset=offset)
        tool_requests["compact"] += 1
        compact_cost += tool_request_tokens("local_ai_repo", {
            "action": "split_changes", "root": str(root), "mode": "summary",
            "base": revisions[0], "head": revisions[1], "limit": 8, "offset": offset,
        }) + tool_response_tokens(page)
        for group in page["clusters"]:
            visible_paths.update(group["files"])
            omitted_paths += group["files_omitted"]
    if not visible_paths <= expected or len(visible_paths) + omitted_paths != len(expected):
        raise ValueError("Historical page projection misreports path coverage")
    compact_projection_ms = _elapsed_ms(compact_started)
    return {
        "workload": "real_committed_range", "comparison": comparison,
        "estimated_tokens": {"raw": raw_cost, "compact_all_pages": compact_cost},
        "estimated_net_difference": raw_cost - compact_cost,
        "transport": {"raw_diff_bytes": raw_diff_bytes, "raw_diff_batches": raw_diff_batches,
                      "raw_response_pages": raw_response_pages},
        "tool_requests": dict(tool_requests),
        "cache": cache.report(),
        "database_operations": cache.database_operations,
        "local_inference_calls": 0,
        "desktop_responsiveness_ms": None,
        "inventory": {"changed_paths": len(expected), "observed_paths": len(observed),
                      "explicitly_listed_paths": len(visible_paths), "omitted_paths": omitted_paths,
                      "patch_coverage_complete": result["patch_coverage_complete"],
                      "semantic_observed_scopes": sum(g["semantic_observed_scopes"] for g in result["clusters"])},
        "method": "Hub JSON transport estimator on actual committed patches, bounded raw path batches, and paginated metadata",
        "limitations": "No cloud calls, billing, model accuracy or review completeness measured; token costs are estimates. Limits: 10000 paths, 64 MiB total diff bytes, 12000 encoded bytes per path batch argument, and 1 MiB per response page.",
        "git_subprocesses": git_subprocesses,
        "performance": {
            "observation_ms": observation_ms, "inventory_ms": inventory_ms,
            "raw_diff_ms": raw_diff_ms, "compact_projection_ms": compact_projection_ms,
            "total_ms": _elapsed_ms(started),
            **{key: round(value, 3) for key, value in phase_ms.items()},
            "process_cpu_ms": round((time.process_time() - cpu_started) * 1000, 3),
            "peak_memory_bytes": _peak_rss_bytes(),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=12)
    parser.add_argument("--lines", type=int, default=120)
    parser.add_argument("--repo", type=Path, help="Existing repository for read-only historical comparison")
    parser.add_argument("--base", help="Base commit for historical benchmark")
    parser.add_argument("--head", default="HEAD", help="Head commit for historical benchmark")
    args = parser.parse_args()
    if args.repo is not None or args.base is not None:
        if args.repo is None or not args.base:
            parser.error("--repo and --base must be supplied together")
        print(json.dumps(measure_history(args.repo, args.base, args.head), indent=2))
        return 0
    if not 2 <= args.files <= 2048:
        parser.error("--files must be between 2 and 2048")
    if not 10 <= args.lines <= 250:
        parser.error("--lines must be between 10 and 250")
    with tempfile.TemporaryDirectory(prefix="hub-change-benchmark-") as tmp:
        print(json.dumps(measure(Path(tmp).resolve(), files=args.files, lines=args.lines), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
