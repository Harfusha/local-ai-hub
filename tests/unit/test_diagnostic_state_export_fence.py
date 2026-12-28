from pathlib import Path

import pytest

from local_ai_hub.diagnostics_export import create_diagnostics_archive


def test_state_log_replacement_cannot_export_outside_state_root(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    log = state / "hub.log"
    log.write_text("public fixture", encoding="utf-8")
    outside = tmp_path / "outside.log"
    outside.write_text("private fixture", encoding="utf-8")
    source = tmp_path / "hub"
    (source / "src" / "local_ai_hub").mkdir(parents=True)
    original_open = Path.open

    def redirected_open(path, *args, **kwargs):
        return original_open(outside if path == log else path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", redirected_open)
    with pytest.raises(ValueError, match="opened diagnostics source escapes approved root"):
        create_diagnostics_archive(state, source_root=source, temp_dir=tmp_path)
