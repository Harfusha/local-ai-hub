from pathlib import Path
import json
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


def external_state(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "data.txt").write_text("original", encoding="utf-8")
    trained = tmp_path / "models" / "trained"
    preprocessing = trained / "preprocessing"
    candidate = trained / "candidate"
    preprocessing.mkdir(parents=True)
    candidate.mkdir()
    (preprocessing / "weights.gguf").write_bytes(b"external weights")
    (candidate / "weights.gguf").write_bytes(b"candidate weights")
    link_directory(preprocessing / "nested", candidate)
    link_directory(state / "models", preprocessing)
    experiments = state / "experiments" / "embedding-retrieval"
    experiments.mkdir(parents=True)
    link_directory(experiments / "candidate", candidate)
    return state, preprocessing, candidate


def test_verified_backup_migration_and_restore_preserve_opaque_models(tmp_path):
    state, preprocessing, candidate = external_state(tmp_path)
    backup = migrations._make_backup(state, 24)
    manifest = migrations._verify_backup_manifest(backup)
    assert set(manifest["external_model_links"]) == {
        "models", "experiments/embedding-retrieval/candidate"
    }
    assert set(manifest["files"]) == {"data.txt"}
    assert not (backup / "models").exists()
    # Changes inside the external store do not invalidate the backup.
    (preprocessing / "weights.gguf").write_bytes(b"changed externally")
    migrations._verify_backup_manifest(backup)

    def apply(staged):
        (staged / "data.txt").write_text("migrated", encoding="utf-8")

    migrations._apply_staged_state_change(state, 24, apply)
    assert (state / "data.txt").read_text(encoding="utf-8") == "migrated"
    assert (state / "models").resolve() == preprocessing.resolve()
    assert (state / "experiments/embedding-retrieval/candidate").resolve() == candidate.resolve()
    migrations.restore_state_backup(state, backup)
    assert (state / "data.txt").read_text(encoding="utf-8") == "original"
    assert (state / "models").resolve() == preprocessing.resolve()
    assert (state / "experiments/embedding-retrieval/candidate").resolve() == candidate.resolve()
    assert (preprocessing / "weights.gguf").read_bytes() == b"changed externally"
    assert (candidate / "weights.gguf").read_bytes() == b"candidate weights"


@pytest.mark.parametrize("relative,target", [
    ("../escape", "/outside"),
    ("unexpected", "/outside"),
    ("models", "relative/path"),
    ("experiments/embedding-retrieval/candidate", "/unrelated/model"),
])
def test_backup_rejects_invalid_external_link_manifest(tmp_path, relative, target):
    state, _, _ = external_state(tmp_path)
    backup = migrations._make_backup(state, 24)
    manifest_path = backup / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["external_model_links"][relative] = target
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises((ValueError, OSError)):
        migrations._verify_backup_manifest(backup)
    with pytest.raises((ValueError, OSError)):
        migrations.restore_state_backup(state, backup)
    assert (state / "data.txt").read_text(encoding="utf-8") == "original"


def test_backup_rejects_unexpected_link_without_following_it(tmp_path):
    state, _, candidate = external_state(tmp_path)
    link_directory(state / "unexpected", candidate)
    with pytest.raises(ValueError, match="symlink or junction"):
        migrations._make_backup(state, 24)

