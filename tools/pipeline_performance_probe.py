"""Opt-in CPU indexing pipeline probe on an isolated synthetic project.

Run with python -m tools.pipeline_performance_probe --files 100.
For an explicitly authorized large run, --allow-large permits a timeout up to
14400 seconds. The default timeout remains 120 seconds.
No model, vector store, network, or installed service is exercised.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import ctypes
from functools import lru_cache
import json
import hashlib
import sys
import shutil
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

if __package__:
    from .checkout_source import bind_checkout_source
    from .release_check import ROOT, candidate_identity
else:  # Direct script execution places tools/ on sys.path.
    from checkout_source import bind_checkout_source
    from release_check import ROOT, candidate_identity

bind_checkout_source(ROOT)

import psutil

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.rag import RAGStore
from local_ai_hub.rag_workspace_router import RAGWorkspaceRouter
from local_ai_hub.services import LocalAIServices

if __package__:
    from .pipeline_vector_probe import make_vector_store, verify_vectors
else:
    from pipeline_vector_probe import make_vector_store, verify_vectors

@lru_cache(maxsize=1)
def _windows_performance_api():
    """Bind the Windows API once. Values returned by it are measured in pages."""
    size = ctypes.c_size_t
    dword = ctypes.c_uint32

    class PerformanceInformation(ctypes.Structure):
        _fields_ = [
            ("cb", dword), ("CommitTotal", size), ("CommitLimit", size),
            ("CommitPeak", size), ("PhysicalTotal", size), ("PhysicalAvailable", size),
            ("SystemCache", size), ("KernelTotal", size), ("KernelPaged", size),
            ("KernelNonpaged", size), ("PageSize", size), ("HandleCount", dword),
            ("ProcessCount", dword), ("ThreadCount", dword),
        ]

    api = ctypes.WinDLL("psapi", use_last_error=True).GetPerformanceInfo
    api.argtypes = [ctypes.POINTER(PerformanceInformation), dword]
    api.restype = ctypes.c_int
    return PerformanceInformation, api


def _system_commit_headroom() -> dict[str, Any]:
    """Report current Windows system commit headroom, or an explicit unavailable state."""
    if sys.platform != "win32":
        return {"status": "unsupported"}
    try:
        info_type, get_info = _windows_performance_api()
        info = info_type()
        info.cb = ctypes.sizeof(info)
        if not get_info(ctypes.byref(info), info.cb):
            return {"status": "unavailable", "reason": f"GetPerformanceInfo error {ctypes.get_last_error()}"}
        if not info.PageSize or not info.CommitLimit or info.CommitTotal > info.CommitLimit:
            return {"status": "unavailable", "reason": "Invalid performance information"}
        return {"status": "available", "committed_bytes": info.CommitTotal * info.PageSize,
                "limit_bytes": info.CommitLimit * info.PageSize,
                "headroom_bytes": (info.CommitLimit - info.CommitTotal) * info.PageSize}
    except (OSError, AttributeError, ValueError, ctypes.ArgumentError) as exc:
        return {"status": "unavailable", "reason": f"{type(exc).__name__}: {str(exc)[:150]}"}


def _sample(process: psutil.Process) -> dict[str, int | None]:
    try:
        io = process.io_counters()
        read, written = io.read_bytes, io.write_bytes
    except (AttributeError, NotImplementedError, psutil.Error):
        read = written = None
    return {"rss_bytes": process.memory_info().rss, "read_bytes": read, "write_bytes": written}


def _fixture_content(index: int) -> bytes:
    return f"def symbol_{index}():\n    return {index}\n".encode("utf-8")


def _manifest_entry(digest: Any, path: str, content_hash: str) -> None:
    name = path.encode("utf-8")
    digest.update(len(name).to_bytes(4, "big"))
    digest.update(name)
    digest.update(bytes.fromhex(content_hash))


def _indexed_workload(con: Any, root: Path, files: int, check_budget: Any) -> str:
    """Verify every indexed path and raw-byte hash against the generated fixture."""
    digest = hashlib.sha256()
    count = 0
    for path, content_hash in con.execute(
        "SELECT path,content_hash FROM file_refs WHERE root=? ORDER BY path", (str(root),)
    ):
        if count % 1024 == 0:
            check_budget()
        if not isinstance(path, str) or not path.startswith("module_") or not path.endswith(".py"):
            raise RuntimeError("Indexed workload contains an unexpected path")
        try:
            index = int(path[7:-3])
        except ValueError as exc:
            raise RuntimeError("Indexed workload contains an invalid path") from exc
        if not 0 <= index < files or path != f"module_{index}.py":
            raise RuntimeError("Indexed workload contains an unexpected path")
        expected = hashlib.sha256(_fixture_content(index)).hexdigest()
        if content_hash != expected:
            raise RuntimeError(f"Indexed workload content changed: {path}")
        _manifest_entry(digest, path, content_hash)
        count += 1
    if count != files:
        raise RuntimeError("Indexed workload file count differs from the fixture")
    return digest.hexdigest()


def _phase_deltas(before: dict[str, int | None], after: dict[str, int | None]) -> dict[str, int | None]:
    result = {}
    for key in ("read_bytes", "write_bytes"):
        first, last = before[key], after[key]
        result[key] = last - first if first is not None and last is not None and last >= first else None
    return result


def run_probe(files: int, timeout: float = 120, *, allow_large: bool = False,
              min_free_mib: int = 1024, max_rss_mib: int = 1024,
              synthetic_vectors: bool = False) -> dict[str, Any]:
    """Return bounded partial evidence on operational failure."""
    started = time.monotonic()
    progress: dict[str, Any] = {"phase": "validation", "project_phase": None,
                                "phase_steps": 0, "phases": {}, "resources": {}}
    try:
        result = _run_probe(files, timeout, allow_large=allow_large, min_free_mib=min_free_mib,
                            max_rss_mib=max_rss_mib, synthetic_vectors=synthetic_vectors, _progress=progress)
        result["success"] = True
        return result
    except Exception as exc:
        if progress["phase"] == "validation":
            raise
        return {"success": False, "scope": "synthetic_cpu_indexing", "synthetic_vectors": synthetic_vectors,
                "files": files,
                "elapsed_seconds": round(time.monotonic() - started, 6),
                "partial": progress, "error": {"type": type(exc).__name__, "message": str(exc)[:500]},
                "probe_source": str(Path(__file__).resolve()), "repo_source": str(ROOT / "src"),
                "limits": {"timeout_seconds": timeout, "min_free_mib": min_free_mib,
                           "max_rss_mib": max_rss_mib, "allow_large": allow_large}}


def _run_probe(files: int, timeout: float, *, allow_large: bool, min_free_mib: int,
               max_rss_mib: int, synthetic_vectors: bool, _progress: dict[str, Any]) -> dict[str, Any]:
    if (type(files) is not int or not 1 <= files <= 100_000
            or type(allow_large) is not bool or type(synthetic_vectors) is not bool
            or type(timeout) not in (int, float)
            or not 0 < timeout <= (14400 if allow_large else 3600)
            or type(min_free_mib) is not int or min_free_mib < 1
            or type(max_rss_mib) is not int or max_rss_mib < 1):
        raise ValueError("Invalid file, timeout, or memory budget")
    if files > 100 and not allow_large:
        raise ValueError("More than 100 files requires explicit allow_large=True")
    _progress["phase"] = "initialization"
    process = psutil.Process()
    started = time.monotonic()

    def check_budget() -> None:
        elapsed = time.monotonic() - started
        available = psutil.virtual_memory().available
        sample = _sample(process)
        rss = sample["rss_bytes"]
        commit = _system_commit_headroom()
        resources = _progress["resources"]
        resources.update(sample, available_bytes=available, system_commit=commit,
                         elapsed_seconds=round(elapsed, 6))
        # These are sampled extrema. A single step can exceed them between checks.
        resources["sample_count"] = resources.get("sample_count", 0) + 1
        resources["sampled_max_rss_bytes"] = max(resources.get("sampled_max_rss_bytes", rss), rss)
        resources["sampled_min_available_bytes"] = min(
            resources.get("sampled_min_available_bytes", available), available)
        if commit["status"] == "available":
            headroom = commit["headroom_bytes"]
            resources["sampled_min_commit_headroom_bytes"] = min(
                resources.get("sampled_min_commit_headroom_bytes", headroom), headroom)
        if elapsed >= timeout:
            raise TimeoutError("Total probe time budget exceeded")
        if available < min_free_mib * 1024**2:
            raise RuntimeError("Available memory below probe budget")
        if rss > max_rss_mib * 1024**2:
            raise RuntimeError("Probe RSS exceeds budget")
        if commit["status"] == "unavailable":
            raise RuntimeError("Windows system commit headroom unavailable")
        if commit["status"] == "available" and commit["headroom_bytes"] < min_free_mib * 1024**2:
            raise RuntimeError("Windows system commit headroom below probe budget")

    _progress["phase"] = "generation"
    check_budget()
    with tempfile.TemporaryDirectory(prefix="hub-pipeline-probe-") as directory:
        base = Path(directory)
        root = base / "project"
        root.mkdir()
        disk_free = shutil.disk_usage(base).free
        _progress["resources"]["disk_free_bytes"] = disk_free
        if disk_free < (512 * 1024**2 + files * 16384):
            raise RuntimeError("Insufficient free disk for probe")
        fixture_digest = hashlib.sha256()
        fixture_bytes = 0
        for i in range(files):
            if i % 100 == 0:
                check_budget()
            name, content = f"module_{i}.py", _fixture_content(i)
            (root / name).write_bytes(content)
            fixture_bytes += len(content)
            _manifest_entry(fixture_digest, name, hashlib.sha256(content).hexdigest())
        workload = {"fixture": "python-symbol-files-v1", "files": files, "source_bytes": fixture_bytes,
                    "generated_manifest_sha256": fixture_digest.hexdigest(),
                    "manifest_order": "numeric_file_index",
                    "vector_mode": "synthetic" if synthetic_vectors else "disabled"}
        config = {
            "server": {"state_dir": str(base / "state"), "auto_start_ollama": False},
            # This isolated corpus may exceed the ordinary repository scan limit.
            "search": {"max_files": files + 1},
            "features": {"rag": True, "local_models": False},
            "ollama": {"enabled": False},
            "preprocessing": {"enabled": False, "reject_temp_projects": False,
                              "require_project_markers": False, "fs_watcher_enabled": False,
                              "disable_llm_card_synthesis": True, "idle_diagnostics_enabled": False,
                              "hot_queries_enabled": False},
        }
        tools = RepositoryTools(config)
        deterministic = DeterministicEngine(config, tools)
        index = CodeIndex(config, tools)
        scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
        services = LocalAIServices(config, None, scheduler, None, None, None, tools,
                                   code_index=index, deterministic=deterministic)
        vector_store, encoder = make_vector_store(config) if synthetic_vectors else (RAGStore(config), None)
        rag = RAGWorkspaceRouter(vector_store)
        pre = ProjectPreprocessor(config, services, rag, scheduler, None, tools,
                                  code_index=index, deterministic=deterministic)
        rag.bind_registry(pre)
        services.set_preprocessor(pre)
        services.set_rag(rag)
        pre.enabled = True
        pre._background_work_allowed = lambda: True
        pre._yield = lambda: False
        pre._gpu_yield = lambda: False
        phases = _progress["phases"]
        warm_embedding_count = None
        try:
            for label, action in (("cold", pre.register), ("warm", pre.refresh)):
                step_metrics: dict[str, dict[str, float | int]] = {}
                _progress.update(phase=label, phase_steps=0, project_phase=None, step_metrics=step_metrics)
                before = _sample(process)
                _progress["phase_before"] = before
                phase_started = time.monotonic()
                result = action(str(root))
                if not result.get("success"):
                    raise RuntimeError(f"{label} registration failed")
                steps = 0
                while True:
                    _progress["phase_elapsed_seconds"] = round(time.monotonic() - phase_started, 6)
                    check_budget()
                    row = dict(pre._project_row(str(root)))
                    _progress["project_phase"] = str(row.get("phase", ""))[:64]
                    _progress["project_status"] = str(row.get("status", ""))[:64]
                    if (row["status"] == "complete" and
                            row["inventory_completed_generation"] >= row["inventory_request_generation"]):
                        break
                    if row["status"] in {"failed", "error", "waiting"}:
                        # Direct stepping bypasses scheduler retry_after. A blocked
                        # phase is not a valid completed cold/warm measurement.
                        reason = str(row.get("last_error") or "unspecified")[:300]
                        _progress["retry_after"] = row.get("retry_after")
                        raise RuntimeError(f"{label} preprocessing {row['status']}: {reason}")
                    step_phase = str(row.get("phase") or "unknown")[:64]
                    if step_phase not in step_metrics and len(step_metrics) >= 32:
                        step_phase = "other"
                    metric = step_metrics.setdefault(step_phase, {"attempts": 0, "total_seconds": 0.0, "max_seconds": 0.0})
                    step_started = time.monotonic()
                    try:
                        pre._step(row)
                    finally:
                        duration = time.monotonic() - step_started
                        metric["attempts"] += 1
                        metric["total_seconds"] = round(metric["total_seconds"] + duration, 6)
                        metric["max_seconds"] = round(max(metric["max_seconds"], duration), 6)
                    steps += 1
                    _progress["phase_steps"] = steps
                elapsed = round(time.monotonic() - phase_started, 6)
                after = _sample(process)
                workspace = str(pre._project_row(str(root))["workspace"])
                stats = rag.workspace_stats([workspace], include_vector_coverage=False).get(workspace, {})
                with pre._db_lock, closing(pre._connect()) as con:
                    refs = con.execute(
                        "SELECT COUNT(*), SUM(CASE WHEN needs_hash=0 AND content_hash<>'' THEN 1 ELSE 0 END) "
                        "FROM file_refs WHERE root=?", (str(root),),
                    ).fetchone()
                    indexed_digest = _indexed_workload(con, root, files, check_budget)
                if label == "cold":
                    workload["indexed_manifest_sha256"] = indexed_digest
                elif indexed_digest != workload["indexed_manifest_sha256"]:
                    raise RuntimeError("Cold and warm indexed workloads differ")
                check_budget()
                coverage = {"expected_files": files, "source_files": int(refs[0]),
                            "hashed_files": int(refs[1] or 0), "rag_files": stats.get("files", 0),
                            "rag_chunked_files": stats.get("chunked_files", 0),
                            "rag_chunks": stats.get("chunks", 0)}
                _progress["coverage"] = coverage
                if (stats.get("coverage_observed") is not True or coverage["source_files"] != files
                        or coverage["hashed_files"] != files or coverage["rag_files"] != files
                        or coverage["rag_chunked_files"] != files or coverage["rag_chunks"] < files):
                    raise RuntimeError(f"{label} complete lexical RAG coverage not confirmed: {coverage}")
                if encoder is not None:
                    check_budget()
                    if label == "warm" and encoder.texts_embedded != warm_embedding_count:
                        raise RuntimeError("Warm unchanged fixture unexpectedly re-embedded")
                    vector_evidence = verify_vectors(vector_store, encoder, workspace, files, check_budget)
                    coverage["synthetic_vectors"] = vector_evidence
                    if label == "cold":
                        warm_embedding_count = encoder.texts_embedded
                    check_budget()
                phases[label] = {"elapsed_seconds": elapsed, "steps": steps, "step_metrics": step_metrics, **coverage,
                                 "indexed_manifest_sha256": indexed_digest,
                                 "before": before, "after": after, "io_delta": _phase_deltas(before, after)}
        finally:
            cleanup_errors = []
            for name, close in (("preprocessor", pre.close), ("index", index.close),
                                ("deterministic", deterministic.close)):
                try:
                    if close() is False:
                        cleanup_errors.append(f"{name} shutdown unconfirmed")
                except Exception as exc:
                    cleanup_errors.append(f"{name}: {type(exc).__name__}: {str(exc)[:150]}")
            _progress["cleanup_errors"] = cleanup_errors
        if cleanup_errors:
            raise RuntimeError("Probe cleanup unconfirmed")
    # Include coverage verification, shutdown and temporary-directory cleanup
    # in the total budget. Individual operations remain non-interruptible.
    check_budget()
    return {"scope": "synthetic_cpu_indexing", "synthetic_vectors": synthetic_vectors,
            "workload": workload,
            "files": files, "phases": phases,
            "resources": _progress["resources"],
            "limitations": ["Real repository profile/map and lexical RAG storage are exercised",
                            ("Synthetic fixture vectors measure storage/retrieval only, not model quality" if synthetic_vectors
                             else "Vector embeddings are disabled"),
                            "Model synthesis, live services and external tools are disabled",
                            "Phase timing and I/O cover indexing; verification and cleanup are outside phase timing",
                            "Process RSS and I/O include probe overhead and other process threads",
                            "Budgets are checked between steps; an individual step may exceed the deadline"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=100)
    parser.add_argument("--timeout", type=float, default=120,
                        help="Total seconds, up to 3600 or 14400 with --allow-large")
    parser.add_argument("--allow-large", action="store_true", help="Permit more than 100 files")
    parser.add_argument("--synthetic-vectors", action="store_true",
                        help="Exercise deterministic fixture vectors without loading a model")
    parser.add_argument("--min-free-mib", type=int, default=1024,
                        help="Minimum available physical memory and Windows system commit headroom")
    parser.add_argument("--max-rss-mib", type=int, default=1024)
    args = parser.parse_args()
    before = candidate_identity(ROOT)
    result = run_probe(args.files, args.timeout, allow_large=args.allow_large,
                       min_free_mib=args.min_free_mib, max_rss_mib=args.max_rss_mib,
                       synthetic_vectors=args.synthetic_vectors)
    after = candidate_identity(ROOT)
    result.update(candidate_before=before, candidate_after=after, candidate_unchanged=before == after)
    result["success"] = result.get("success") is True and before == after
    print(json.dumps(result, indent=2))
    return 0 if result.get("success") is True and before == after else 1


if __name__ == "__main__":
    raise SystemExit(main())
