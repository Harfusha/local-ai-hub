import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import model_distribution


@pytest.mark.parametrize(("returncode", "expected"), [(0, True), (1, False)])
def test_ollama_registration_discards_unused_output_and_uses_bounded_runner(
    tmp_path: Path, monkeypatch, returncode: int, expected: bool,
):
    artifact = tmp_path / "fixture.gguf"
    artifact.write_bytes(b"synthetic gguf artifact")
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=returncode)

    monkeypatch.setattr(model_distribution.shutil, "which", lambda _name: "ollama-test")
    monkeypatch.setattr(model_distribution, "run_hidden", run)

    assert model_distribution.register_gguf_in_ollama("fixture:1", artifact) is expected
    assert len(calls) == 1
    argv, kwargs = calls[0]
    assert argv[:3] == ["ollama-test", "create", "fixture:1"]
    assert argv[3] == "-f"
    assert kwargs["stdout"] == subprocess.DEVNULL
    assert kwargs["stderr"] == subprocess.DEVNULL
    assert kwargs["timeout"] == 120
    assert kwargs["check"] is False
    assert "capture_output" not in kwargs
    assert not Path(argv[4]).exists()
