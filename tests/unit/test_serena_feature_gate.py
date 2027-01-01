from __future__ import annotations

import importlib.util
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import local_ai_hub
from local_ai_hub import external_tools
from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import generate_mcp_configs
from local_ai_hub.preprocess import _RetryablePreprocessingError
from local_ai_hub.preprocess_phases import PreprocessPhaseMixin


@pytest.fixture(scope="module")
def setup_module():
    root = Path(local_ai_hub.__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("local_ai_hub_setup", root / "tools" / "setup.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("features,settings,expected_runtime,expected_direct", [
    ({}, {}, True, True),
    ({"code_intelligence": False}, {}, False, False),
    ({}, {"enabled": False}, False, False),
    ({}, {"serena_enabled": False}, False, False),
    ({}, {"direct_agent_mcp": False}, True, False),
    ({"repo": False}, {}, True, False),
])
def test_serena_effective_feature_gates_runtime_preprocessing_and_direct_mcp(
    monkeypatch, tmp_path, setup_module, features, settings, expected_runtime, expected_direct,
):
    cfg = {
        "features": features,
        "code_intelligence": {"direct_agent_mcp": True, **settings},
        "setup": {"install_dir": str(tmp_path)},
    }
    observed = []

    class FakeThread:
        def __init__(self, *, target, name, daemon):
            observed.append("thread_constructed")

        def start(self):
            observed.append("thread_start")

        def join(self, **kwargs):
            pass

    monkeypatch.setattr(external_tools, "threading", SimpleNamespace(
        Lock=threading.Lock, RLock=threading.RLock,
        Thread=FakeThread, current_thread=threading.current_thread,
    ))

    def fake_resolve(self, backend):
        assert backend == "serena"
        observed.append("resolve")
        return str(tmp_path / "serena")

    def unexpected(*args, **kwargs):
        raise AssertionError("disabled or synthetic checks must not reach process/DB/revision work")

    monkeypatch.setattr(external_tools.ExternalCodeIntelligence, "_resolve_command", fake_resolve)
    monkeypatch.setattr(external_tools, "popen_managed", unexpected)
    backend = external_tools.ExternalCodeIntelligence(cfg)
    try:
        assert backend.serena_enabled is expected_runtime
        assert observed == (["resolve", "thread_constructed", "thread_start"] if expected_runtime else [])
        if not expected_runtime:
            assert backend._backend_health["serena"]["state"] == "disabled"
            assert not backend.backend_available("serena")

        progressed = []
        scheduler_calls = []

        def limited_scheduler():
            scheduler_calls.append("scheduler")
            return False

        fake_preprocessor = SimpleNamespace(
            config=cfg, external_tools=backend,
            _set_project=lambda root, **kwargs: progressed.append((root, kwargs)),
            _scheduler_background_allowed=limited_scheduler,
            _external_revision=unexpected, _connect=unexpected,
        )
        def step():
            return PreprocessPhaseMixin._step_external_index(
                fake_preprocessor, {"root": "synthetic-project"}, "serena", "lexical",
            )

        if expected_runtime:
            with pytest.raises(_RetryablePreprocessingError) as deferred:
                step()
            assert deferred.value.error_code == "external_index_background_deferred"
            assert deferred.value.retry_after_seconds == 60.0
        else:
            assert step() is True
        assert scheduler_calls == (["scheduler"] if expected_runtime else [])
        assert progressed == ([] if expected_runtime else [("synthetic-project", {"phase": "lexical"})])

        # Direct Serena remains opt-in and follows the effective public capability,
        # while disabling it never removes the ordinary Hub deterministic entry.
        path = tmp_path / "serena"
        runtime_entries = generate_mcp_configs(cfg, tmp_path, tmp_path / "python", path, "codex")
        setup_entries = setup_module.build_mcp_entries(tmp_path, tmp_path / "python", path, "codex", cfg)
        assert ("serena" in runtime_entries) is expected_direct
        assert ("serena" in setup_entries) is expected_direct
        assert "local-ai" in runtime_entries and "local-ai" in setup_entries
        fs = FeatureSet(cfg)
        assert bool(fs.serena and cfg["code_intelligence"]["direct_agent_mcp"]) is expected_direct
        if expected_direct:
            assert runtime_entries["serena"]["args"][1:3] == ["--context", "codex"]
            assert setup_entries["serena"]["args"][1:3] == ["--context", "codex"]
    finally:
        backend.close()
