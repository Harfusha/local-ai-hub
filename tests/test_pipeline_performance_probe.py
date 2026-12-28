from pathlib import Path
import sys
from types import ModuleType

import pytest

from tools.checkout_source import bind_checkout_source
from tools.pipeline_performance_probe import run_probe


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


@pytest.mark.parametrize("files,timeout", [(0, 10), (100_001, 10), (True, 10), (1, 0), (1, 3601)])
def test_probe_rejects_out_of_bounds_work(files, timeout):
    with pytest.raises(ValueError):
        run_probe(files, timeout)


def test_probe_runs_isolated_cold_and_warm_indexing():
    result = run_probe(2, timeout=30)
    assert result["scope"] == "synthetic_cpu_indexing"
    assert result["files"] == 2
    for phase in ("cold", "warm"):
        measurement = result["phases"][phase]
        assert measurement["steps"] > 0
        assert measurement["elapsed_seconds"] > 0
        assert measurement["after"]["rss_bytes"] > 0
    assert result["limitations"]
