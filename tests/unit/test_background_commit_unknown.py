from types import SimpleNamespace

import pytest

from local_ai_hub import background_gpu, hardware


@pytest.mark.parametrize("commit", [None, -1, True, "unknown"])
def test_windows_background_requires_known_commit(monkeypatch, commit):
    monkeypatch.setattr(background_gpu, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(background_gpu, "Path", lambda _: SimpleNamespace(exists=lambda: False))
    monkeypatch.setattr(hardware, "_cached_memory_bytes", lambda: (16 << 30, 8 << 30))
    monkeypatch.setattr(hardware, "_windows_commit_available_bytes", lambda: commit)
    assert background_gpu._host_memory_admission() == "system_memory_telemetry_unavailable"
