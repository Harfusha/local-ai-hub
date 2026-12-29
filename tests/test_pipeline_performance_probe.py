from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest

from tools.checkout_source import bind_checkout_source
from tools.pipeline_performance_probe import run_probe


@pytest.fixture(autouse=True)
def stable_probe_memory(monkeypatch):
    """Keep functional tests independent of host pressure; guard tests override these values."""
    from tools import pipeline_performance_probe as probe

    monkeypatch.setattr(probe.psutil, "virtual_memory", lambda: SimpleNamespace(available=8 * 1024**3))
    monkeypatch.setattr(probe, "_system_commit_headroom",
                        lambda: {"status": "available", "headroom_bytes": 8 * 1024**3})


def test_checkout_binding_rejects_foreign_loaded_package(tmp_path, monkeypatch):
    package = tmp_path / "src" / "local_ai_hub"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    foreign = ModuleType("local_ai_hub")
    foreign.__file__ = str(tmp_path / "installed" / "__init__.py")
    monkeypatch.setitem(sys.modules, "local_ai_hub", foreign)
    with pytest.raises(RuntimeError, match="Foreign Hub module"):
        bind_checkout_source(tmp_path)


def test_checkout_binding_prefers_source(tmp_path, monkeypatch):
    package = tmp_path / "src" / "local_ai_hub"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    for name in tuple(sys.modules):
        if name == "local_ai_hub" or name.startswith("local_ai_hub."):
            monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(sys, "path", list(sys.path))
    assert bind_checkout_source(tmp_path) == tmp_path / "src"
    assert Path(sys.path[0]) == tmp_path / "src"


def test_probe_configures_isolated_inventory_limit(monkeypatch):
    from tools import pipeline_performance_probe as probe

    def capture(config):
        assert config["search"]["max_files"] == 4
        raise RuntimeError("stop before indexing")

    monkeypatch.setattr(probe, "RepositoryTools", capture)
    report = run_probe(3)
    assert report["success"] is False
    assert report["error"]["message"] == "stop before indexing"


@pytest.mark.parametrize("status", ["error", "waiting"])
def test_probe_reports_inventory_error_without_spinning(monkeypatch, status):
    from tools import pipeline_performance_probe as probe

    steps = []

    def fail_inventory(self, row):
        steps.append(True)
        self._set_project(row["root"], status=status, last_error="inventory_incomplete:file_limit",
                          retry_after=9999999999)
        return False

    monkeypatch.setattr(probe.ProjectPreprocessor, "_step", fail_inventory)
    report = run_probe(1, timeout=30)
    assert report["success"] is False
    assert report["partial"]["phase"] == "cold"
    assert report["partial"]["phase_steps"] == 1
    assert "inventory_incomplete:file_limit" in report["error"]["message"]
    assert steps == [True]


def test_probe_rejects_partial_rag_coverage(monkeypatch):
    from tools import pipeline_performance_probe as probe

    original = probe.RAGWorkspaceRouter.workspace_stats

    def incomplete(self, workspaces, **options):
        result = original(self, workspaces, **options)
        if options.get("include_vector_coverage") is False:
            for stats in result.values():
                stats["files"] = 1
                stats["chunked_files"] = 1
        return result

    monkeypatch.setattr(probe.RAGWorkspaceRouter, "workspace_stats", incomplete)
    report = run_probe(2, timeout=30)
    assert report["success"] is False
    assert report["partial"]["coverage"]["expected_files"] == 2
    assert report["partial"]["coverage"]["rag_files"] == 1
    assert "coverage not confirmed" in report["error"]["message"]


def test_extended_timeout_requires_explicit_opt_in(monkeypatch):
    from tools import pipeline_performance_probe as probe
    from types import SimpleNamespace

    monkeypatch.setattr(probe.psutil, "virtual_memory", lambda: SimpleNamespace(available=0))
    with pytest.raises(ValueError):
        run_probe(1, timeout=3601)
    with pytest.raises(ValueError):
        run_probe(1, timeout=14401, allow_large=True)
    report = run_probe(1, timeout=14400, allow_large=True)
    assert report["success"] is False
    assert report["partial"]["resources"]["available_bytes"] == 0


def test_large_probe_requires_explicit_opt_in():
    with pytest.raises(ValueError, match="allow_large"):
        run_probe(101)


def test_probe_rejects_insufficient_memory_before_generation(monkeypatch):
    from tools import pipeline_performance_probe as probe
    from types import SimpleNamespace

    monkeypatch.setattr(probe.psutil, "virtual_memory", lambda: SimpleNamespace(available=0))
    report = run_probe(1)
    assert report["success"] is False
    assert report["partial"]["phase"] == "generation"
    assert report["partial"]["resources"]["available_bytes"] == 0
    assert "Available memory" in report["error"]["message"]


def test_probe_reports_partial_phase_and_closes_after_budget_failure(monkeypatch):
    from tools import pipeline_performance_probe as probe
    from types import SimpleNamespace

    checks = 0
    closed = []
    original_close = probe.ProjectPreprocessor.close

    def memory():
        nonlocal checks
        checks += 1
        return SimpleNamespace(available=(8192 * 1024**2 if checks <= 3 else 0))

    def close(self):
        closed.append(True)
        return original_close(self)

    monkeypatch.setattr(probe.psutil, "virtual_memory", memory)
    monkeypatch.setattr(probe.ProjectPreprocessor, "close", close)
    report = run_probe(1, timeout=30)
    assert report["success"] is False
    assert report["partial"]["phase"] == "cold"
    assert report["partial"]["phase_steps"] == 1
    assert report["partial"]["resources"]["available_bytes"] == 0
    assert report["partial"]["cleanup_errors"] == []
    assert closed == [True]


def test_probe_cli_returns_nonzero_with_candidate_identity(monkeypatch, capsys):
    import json
    import sys
    from tools import pipeline_performance_probe as probe

    monkeypatch.setattr(sys, "argv", ["probe", "--files", "1"])
    monkeypatch.setattr(probe, "candidate_identity", lambda _root: {"revision": "fixture"})
    monkeypatch.setattr(probe, "run_probe", lambda *a, **k: {"success": False, "partial": {"phase": "cold"}})
    assert probe.main() == 1
    report = json.loads(capsys.readouterr().out)
    assert report["candidate_unchanged"] is True
    assert report["candidate_before"] == report["candidate_after"] == {"revision": "fixture"}


def test_probe_cli_rejects_changed_candidate(monkeypatch, capsys):
    import json
    import sys
    from tools import pipeline_performance_probe as probe

    identities = iter(({"revision": "before"}, {"revision": "after"}))
    monkeypatch.setattr(sys, "argv", ["probe", "--files", "1"])
    monkeypatch.setattr(probe, "candidate_identity", lambda _root: next(identities))
    monkeypatch.setattr(probe, "run_probe", lambda *a, **k: {"success": True})
    assert probe.main() == 1
    report = json.loads(capsys.readouterr().out)
    assert report["success"] is False
    assert report["candidate_unchanged"] is False


@pytest.mark.parametrize("files,timeout", [(0, 10), (100_001, 10), (True, 10), (1, 0), (1, 3601)])
def test_probe_rejects_out_of_bounds_work(files, timeout):
    with pytest.raises(ValueError):
        run_probe(files, timeout)


@pytest.mark.parametrize("commit,reason", [
    ({"status": "available", "headroom_bytes": 1}, "commit headroom below"),
    ({"status": "unavailable", "reason": "injected"}, "commit headroom unavailable"),
])
def test_probe_rejects_insufficient_or_unknown_windows_commit(monkeypatch, commit, reason):
    from types import SimpleNamespace
    from tools import pipeline_performance_probe as probe

    monkeypatch.setattr(probe.psutil, "virtual_memory", lambda: SimpleNamespace(available=8 * 1024**3))
    monkeypatch.setattr(probe, "_system_commit_headroom", lambda: commit)
    report = probe.run_probe(1)
    assert report["success"] is False
    assert reason in report["error"]["message"]
    assert report["partial"]["resources"]["system_commit"] == commit


def test_probe_enforces_timeout_after_warm_coverage(monkeypatch):
    import time
    from types import SimpleNamespace
    from tools import pipeline_performance_probe as probe

    clock_offset = 0
    calls = 0
    original = probe._indexed_workload

    def coverage(*args, **kwargs):
        nonlocal clock_offset, calls
        result = original(*args, **kwargs)
        calls += 1
        if calls == 2:
            clock_offset = 31
        return result

    monkeypatch.setattr(probe, "time", SimpleNamespace(monotonic=lambda: time.monotonic() + clock_offset))
    monkeypatch.setattr(probe, "_indexed_workload", coverage)
    result = probe.run_probe(1, timeout=30)
    assert result["success"] is False
    assert result["error"]["type"] == "TimeoutError"
    assert result["partial"]["phase"] == "warm"


def test_indexed_workload_rejects_changed_source_hash(tmp_path):
    import hashlib
    import sqlite3
    from contextlib import closing
    from tools import pipeline_performance_probe as probe

    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT)")
        digest = hashlib.sha256(probe._fixture_content(0)).hexdigest()
        con.execute("INSERT INTO file_refs VALUES(?,?,?)", (str(tmp_path), "module_0.py", digest))
        assert len(probe._indexed_workload(con, tmp_path, 1, lambda: None)) == 64
        con.execute("UPDATE file_refs SET content_hash=?", ("0" * 64,))
        with pytest.raises(RuntimeError, match="content changed"):
            probe._indexed_workload(con, tmp_path, 1, lambda: None)


def test_probe_io_deltas_do_not_invent_unavailable_or_reset_counters():
    from tools.pipeline_performance_probe import _phase_deltas

    assert _phase_deltas({"read_bytes": 10, "write_bytes": None},
                         {"read_bytes": 15, "write_bytes": 20}) == {"read_bytes": 5, "write_bytes": None}
    assert _phase_deltas({"read_bytes": 10, "write_bytes": 9},
                         {"read_bytes": 1, "write_bytes": 10}) == {"read_bytes": None, "write_bytes": 1}


def test_probe_runs_isolated_cold_and_warm_indexing():
    result = run_probe(2, timeout=30)
    assert result["scope"] == "synthetic_cpu_indexing"
    assert result["files"] == 2
    assert result["success"] is True
    assert result["workload"]["fixture"] == "python-symbol-files-v1"
    assert result["workload"]["indexed_manifest_sha256"] == result["phases"]["cold"]["indexed_manifest_sha256"]
    assert result["phases"]["cold"]["indexed_manifest_sha256"] == result["phases"]["warm"]["indexed_manifest_sha256"]
    for phase in ("cold", "warm"):
        measurement = result["phases"][phase]
        assert measurement["steps"] > 0
        assert measurement["elapsed_seconds"] > 0
        assert measurement["after"]["rss_bytes"] > 0
        assert measurement["source_files"] == measurement["hashed_files"] == 2
        assert measurement["rag_files"] == measurement["rag_chunked_files"] == 2
        assert measurement["rag_chunks"] >= 2
    assert result["limitations"]
