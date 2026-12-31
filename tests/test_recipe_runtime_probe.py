import hashlib
from types import SimpleNamespace

import pytest

from local_ai_hub import recipe_runtime_probe as probe


@pytest.fixture
def staged(tmp_path, monkeypatch):
    executable = tmp_path / "llama-server.exe"
    executable.write_bytes(b"fixture")
    sha = hashlib.sha256(b"fixture").hexdigest()
    stage = SimpleNamespace(profile_id="fixture", manifest_sha256="manifest", capability_id="cap",
        members=[SimpleNamespace(kind="runtime", destination=str(executable), size_bytes=7, sha256=sha),
                 SimpleNamespace(kind="model", destination=str(tmp_path / "model.gguf"))])
    profile = {"runtime_files": [(executable.name, 7, sha)],
               "runtime": {"executable_sha256": sha}, "model": "fixture",
               "artifacts": [{"sha256": "a" * 64}]}
    monkeypatch.setattr(probe, "compose_portable_stock_pack",
                        lambda _: SimpleNamespace(manifest_sha256="manifest", capability_id="cap"))
    monkeypatch.setattr(probe.stock, "_profile", lambda _: profile)
    calls = []
    monkeypatch.setattr(probe, "_isolated_options",
                        lambda path: calls.append(path) or frozenset({"--port", "--host"}))
    monkeypatch.setattr(probe.native, "SelectedStockLlamaServerCommandFactory",
                        lambda _: lambda *a: SimpleNamespace(argv=(str(executable), "--port", "1")))
    return stage, executable, calls


def test_probe_verifies_runtime_and_reports_only_syntax(staged):
    stage, executable, calls = staged
    with pytest.raises(ValueError, match="authorization_required"):
        probe.probe_staged_recipe_runtime(stage, probe_authorized=False)
    assert not calls
    result = probe.probe_staged_recipe_runtime(stage, probe_authorized=True)
    assert calls == [executable]
    assert result["command_template"][-1] == "<allocated-loopback-port>"
    assert result["advertised_options"] == ["--host", "--port"]
    assert result["model_loaded"] is False
    assert result["device_placement_verified"] is False
    assert result["precision_values_verified"] is False


def test_probe_rejects_changed_or_unpinned_runtime_before_execution(staged):
    stage, executable, calls = staged
    executable.write_bytes(b"changed")
    with pytest.raises(ValueError, match="digest_mismatch"):
        probe.probe_staged_recipe_runtime(stage, probe_authorized=True)
    assert not calls
    executable.write_bytes(b"fixture")
    (executable.parent / "extra.dll").write_bytes(b"untrusted")
    with pytest.raises(ValueError, match="unpinned_binary"):
        probe.probe_staged_recipe_runtime(stage, probe_authorized=True)
    assert not calls


def test_help_probe_uses_isolated_process_and_checks_reported_syntax(tmp_path, monkeypatch):
    executable = tmp_path / "llama-server.exe"
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout="--spec-type draft-dflash2 --ctx-size")

    monkeypatch.setattr(probe.subprocess, "run", run)
    options = probe._isolated_options(executable)
    assert options == frozenset({"--spec-type", "spec-type:draft-dflash2", "--ctx-size"})
    argv, kwargs = calls[0]
    assert argv == [str(executable), "--help"]
    assert kwargs["cwd"] == tmp_path
    assert kwargs["shell"] is False
    assert kwargs["timeout"] == 3
