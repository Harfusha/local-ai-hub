"""Opt-in CPU indexing pipeline probe on an isolated synthetic project.

Run with python -m tools.pipeline_performance_probe --files 100.
No model, vector store, network, or installed service is exercised.
"""
from __future__ import annotations

import argparse
import json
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

def _sample(process: psutil.Process) -> dict[str, int | None]:
    try:
        io = process.io_counters()
        read, written = io.read_bytes, io.write_bytes
    except (AttributeError, NotImplementedError, psutil.Error):
        read = written = None
    return {"rss_bytes": process.memory_info().rss, "read_bytes": read, "write_bytes": written}


def run_probe(files: int, timeout: float = 120) -> dict[str, Any]:
    if type(files) is not int or not 1 <= files <= 100_000 or not 0 < timeout <= 3600:
        raise ValueError("files must be 1..100000 and timeout must be 0..3600 seconds")
    process = psutil.Process()
    with tempfile.TemporaryDirectory(prefix="hub-pipeline-probe-") as directory:
        base = Path(directory)
        root = base / "project"
        root.mkdir()
        for i in range(files):
            (root / f"module_{i}.py").write_text(
                f"def symbol_{i}():\n    return {i}\n", encoding="utf-8"
            )
        config = {
            "server": {"state_dir": str(base / "state"), "auto_start_ollama": False},
            "features": {"rag": False, "local_models": False},
            "ollama": {"enabled": False},
            "preprocessing": {"enabled": False, "reject_temp_projects": False,
                              "require_project_markers": False, "fs_watcher_enabled": False,
                              "disable_llm_card_synthesis": True, "idle_diagnostics_enabled": False,
                              "hot_queries_enabled": False},
        }
        tools = RepositoryTools(config)
        deterministic = DeterministicEngine(config, tools)
        index = CodeIndex(config, tools)
        services = SimpleNamespace(repo_profile=lambda _: {}, repo_map=lambda *_: {})
        scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
        pre = ProjectPreprocessor(config, services, SimpleNamespace(index_reset=False, workspace_id=str),
                                  scheduler, SimpleNamespace(), tools, code_index=index, deterministic=deterministic)
        pre.enabled = True
        pre._background_work_allowed = lambda: True
        pre._yield = lambda: False
        pre._gpu_yield = lambda: False
        phases = {}
        try:
            for label, action in (("cold", pre.register), ("warm", pre.refresh)):
                before = _sample(process)
                started = time.monotonic()
                result = action(str(root))
                if not result.get("success"):
                    raise RuntimeError(f"{label} registration failed")
                steps = 0
                while time.monotonic() - started < timeout:
                    row = dict(pre._project_row(str(root)))
                    if (row["status"] == "complete" and
                            row["inventory_completed_generation"] >= row["inventory_request_generation"]):
                        break
                    if row["status"] == "failed":
                        raise RuntimeError(f"{label} preprocessing failed")
                    pre._step(row)
                    steps += 1
                else:
                    raise TimeoutError(f"{label} preprocessing timed out")
                phases[label] = {"elapsed_seconds": round(time.monotonic() - started, 6),
                                 "steps": steps, "before": before, "after": _sample(process)}
        finally:
            if not pre.close():
                raise RuntimeError("preprocessor shutdown unconfirmed")
            index.close()
            deterministic.close()
    return {"scope": "synthetic_cpu_indexing", "files": files, "phases": phases,
            "limitations": ["No vector indexing, model synthesis, or external tools",
                            "Repository profile and map are stubbed",
                            "Process RSS and I/O include probe overhead"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=100)
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args()
    before = candidate_identity(ROOT)
    result = run_probe(args.files, args.timeout)
    after = candidate_identity(ROOT)
    result.update(candidate_before=before, candidate_after=after, candidate_unchanged=before == after)
    print(json.dumps(result, indent=2))
    return 0 if before == after else 1


if __name__ == "__main__":
    raise SystemExit(main())
