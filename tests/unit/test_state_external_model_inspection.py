from pathlib import Path
import os
import subprocess

import pytest

from tools import state_migrations as migrations


def link_directory(link: Path, target: Path) -> None:
    if os.name == "nt":
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                                capture_output=True, text=True, check=False)
        if result.returncode:
            pytest.skip(f"Directory junction unavailable: {result.stderr}")
        return
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"Directory symlinks unavailable: {exc}")


def test_current_inspection_skips_only_external_model_directories(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    trained = tmp_path / "models" / "trained"
    preprocessing = trained / "preprocessing"
    candidate = trained / "candidate"
    preprocessing.mkdir(parents=True)
    candidate.mkdir()
    link_directory(state / "models", preprocessing)
    experiments = state / "experiments" / "embedding-retrieval"
    experiments.mkdir(parents=True)
    link_directory(experiments / "candidate", candidate)
    # An external model's own links must never be traversed.
    link_directory(preprocessing / "nested", candidate)
    assert migrations._reject_links(state, inspect_external_models=True)
    with pytest.raises(ValueError, match="symlink or junction"):
        migrations._reject_links(state)
    link_directory(state / "unexpected", candidate)
    with pytest.raises(ValueError, match="symlink or junction"):
        migrations._reject_links(state, inspect_external_models=True)


def test_older_state_still_rejects_model_link(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    target = tmp_path / "external"
    target.mkdir()
    link_directory(state / "models", target)
    monkeypatch.setattr(migrations, "read_state_version", lambda _: 23)
    with pytest.raises(ValueError, match="symlink or junction"):
        migrations.inspect_state_migration_path(state, target_version=24)
