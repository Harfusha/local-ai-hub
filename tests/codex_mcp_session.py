"""Isolate import-time Codex MCP schema selection from the parent test process."""
import os
from pathlib import Path
import runpy
import subprocess
import sys


def run_codex_mcp_session(test_file: str, tmp_path: Path) -> None:
    # Adapter selection and schema registration happen at import. A fresh
    # stdio bootstrap also isolates earlier shared-HTTP or generic imports.
    config = tmp_path / "config.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        '[hardware]\nprofile = "high"\n[features]\ntasks = true\nlocal_models = true\n'
        '[models]\nfast_code = "fixture-text"\n[ollama]\nenabled = true\n',
        encoding="utf-8",
    )
    source = Path(__file__).resolve().parents[1] / "src"
    env = {**os.environ, "PYTHONPATH": str(source), "LOCAL_AI_AGENT": "codex",
           "LOCAL_AI_AGENT_PROFILE": "codex", "LOCAL_AI_CONFIG": str(config),
           "LOCAL_AI_STATE_DIR": str(tmp_path / "state")}
    env.pop("PYTHONOPTIMIZE", None)
    result = subprocess.run(
        [sys.executable, "-B", str(Path(__file__).resolve()), str(Path(test_file).resolve())], cwd=tmp_path,
        env=env, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr


def _check_session(test_file: str) -> None:
    from pytest import MonkeyPatch
    from local_ai_hub import mcp_server
    from local_ai_hub.operational_mode import OperationalModeSnapshot

    check = runpy.run_path(test_file)["_check_codex_mcp_session"]
    assert mcp_server._client_adapter.client_id == "codex"
    with MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(mcp_server, "_STATIC_SURFACE_ATTEMPTED", True)
        monkeypatch.setattr(mcp_server, "_STATIC_SURFACE_RECEIPT", None)
        monkeypatch.setattr(mcp_server, "_STATIC_SURFACE_FEATURES", None)
        monkeypatch.setattr(mcp_server, "_STATIC_SURFACE_TASK", None)
        monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 0, None))
        monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _: None)
        monkeypatch.setattr(mcp_server.CLIENT, "ensure_server",
                            lambda *a, **k: (_ for _ in ()).throw(AssertionError("no actual server")))
        check(mcp_server, monkeypatch)


if __name__ == "__main__":
    _check_session(sys.argv[1])
