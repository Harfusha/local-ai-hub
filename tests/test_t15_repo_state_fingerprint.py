from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from local_ai_hub.project_identity import repository_snapshot_id
from local_ai_hub.repo_state import RepoStateTracker


@pytest.mark.parametrize("global_flush", [False, True])
@pytest.mark.parametrize("degraded", [False, True])
def test_invalidation_discards_inflight_fingerprint(tmp_path, monkeypatch, global_flush, degraded):
    tracker = RepoStateTracker({})
    source = tmp_path / "changing.txt"
    source.write_text("before")
    root = str(tmp_path)
    observed = []
    filesystem = tracker._filesystem_result

    def run_git(*args, **kwargs):
        if degraded:
            raise OSError("no git")
        return subprocess.CompletedProcess(args, 128, stdout=b"")

    def filesystem_then_invalidate(*args, **kwargs):
        result = filesystem(*args, **kwargs)
        observed.append(result["fingerprint"])
        if len(observed) == 1:
            source.write_text("after mutation")
            tracker.invalidate(None if global_flush else root)
        return result

    monkeypatch.setattr(tracker, "_run_git", run_git)
    monkeypatch.setattr(tracker, "_filesystem_result", filesystem_then_invalidate)
    first = tracker.fingerprint(root)
    cached = tracker.fingerprint(root)
    assert len(observed) == 2 and observed[0] != observed[1]
    assert first["fingerprint"] == cached["fingerprint"] == observed[1]
    assert not tracker._generations


def test_changed_file_signature_reads_metadata_once(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    source = root / "changed.py"
    source.write_bytes(b"value = 1\n")
    stat = Path.stat
    expected = stat(source)
    calls = []

    def tracked_stat(path, *args, **kwargs):
        if path == source:
            calls.append(path)
        return stat(path, *args, **kwargs)

    # Isolate metadata reads from platform-specific work in path resolution.
    monkeypatch.setattr(Path, "resolve", lambda path, **_kwargs: path)
    monkeypatch.setattr(Path, "stat", tracked_stat)
    result = RepoStateTracker({})._path_signature(root, "changed.py")

    assert result == (expected.st_mtime_ns, expected.st_size, expected.st_ctime_ns, expected.st_ino)
    assert calls == [source]


def test_fingerprint_collapses_git_probes_and_detects_immediate_change(tmp_path, monkeypatch) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    source = repo / "app.py"
    source.write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "baseline"], cwd=repo, check=True)

    tracker = RepoStateTracker({"workspace_cache": {"fingerprint_ttl_seconds": 60.0}})
    original_run_git = tracker._run_git
    calls: list[tuple[str, ...]] = []

    def record_run_git(root, *args, timeout=8.0):
        calls.append(tuple(args))
        return original_run_git(root, *args, timeout=timeout)

    monkeypatch.setattr(tracker, "_run_git", record_run_git)
    baseline = tracker.fingerprint(str(repo), force=True)
    expected_status = (
        "status", "--porcelain=v2", "-z", "--untracked-files=all", "--branch",
        "--", ".", ":(exclude).local-ai-hub/agent-os/**", ":(exclude).local-ai-hub/plans/**",
    )
    assert calls == [expected_status]
    assert baseline["head"] == subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=repo, text=True
    ).strip()
    assert baseline["dirty"] is False

    source.write_text("value = 2\n", encoding="utf-8")
    changed = tracker.fingerprint(str(repo), force=True)

    assert calls == [expected_status, expected_status]
    assert changed["dirty"] is True
    assert changed["changed_paths"] == ["app.py"]
    assert changed["fingerprint"] != baseline["fingerprint"]


def test_porcelain_v2_parser_keeps_rename_paths_and_unborn_identity() -> None:
    raw = (
        b"# branch.oid (initial)\0# branch.head (initial)\0"
        b"2 R. N... 100644 100644 100644 abc abc R100 new name.py\0old name.py\0"
        b"? loose file.txt\0"
    )

    head, status, changed = RepoStateTracker._parse_porcelain_v2(raw)

    assert head == ""
    assert status == (
        b"2 R. N... 100644 100644 100644 abc abc R100 new name.py\0"
        b"old name.py\0? loose file.txt\0"
    )
    assert changed == ["loose file.txt", "new name.py", "old name.py"]


@pytest.mark.parametrize("tracked_progress", [False, True])
def test_source_fingerprints_ignore_progress_but_retain_source_and_manifest(
    tmp_path: Path, tracked_progress: bool,
) -> None:
    root = tmp_path / "repo"
    root.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "user.name", "Source snapshot fixture")
    source = root / "app.py"
    source.write_text("value = 1\n", encoding="utf-8")
    git("add", "app.py")
    git("commit", "-qm", "source baseline")
    manifest = root / ".local-ai-hub" / "project.json"
    manifest.parent.mkdir()
    manifest.write_text('{"schema_version": 1}\n', encoding="utf-8")
    progress = [
        root / ".local-ai-hub" / "agent-os" / "tasks" / "task.json",
        root / ".local-ai-hub" / "plans" / "plan.json",
    ]
    for path in progress:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"phase": "planned"}\n', encoding="utf-8")
    if tracked_progress:
        git("add", ".local-ai-hub")
        git("commit", "-qm", "publish plan")
    tracker = RepoStateTracker({"rag": {"ignore_dirs": [".git", ".local-ai-hub"]}})

    def fingerprints() -> tuple[str, str]:
        return tracker.fingerprint(str(root), force=True)["fingerprint"], repository_snapshot_id(root)

    baseline = fingerprints()
    for path in progress:
        path.write_text('{"phase": "verifying"}\n', encoding="utf-8")
    assert fingerprints() == baseline
    # Staged canonical publication must not change a receipt either.
    git("add", ".local-ai-hub/agent-os", ".local-ai-hub/plans")
    assert fingerprints() == baseline

    for path, value in (
        (manifest, '{"schema_version": 1, "mode": "shared"}\n'),
        (root / ".local-ai.toml", '[commands]\ntest = "pytest"\n'),
        (source, "value = 2\n"),
        (root / "new_source.py", "new_value = 1\n"),
        (root / ".local-ai-hub" / "plans-extra.json", '{"source": true}\n'),
    ):
        before = fingerprints()
        path.write_text(value, encoding="utf-8")
        after = fingerprints()
        assert all(old != new for old, new in zip(before, after)), path

    # HEAD remains authoritative even for a commit that publishes only progress.
    before_commit = fingerprints()
    git("commit", "-qm", "publish progress")
    assert all(old != new for old, new in zip(before_commit, fingerprints()))


def test_filesystem_fingerprint_keeps_manifest_when_search_ignores_hub_metadata(tmp_path: Path) -> None:
    manifest = tmp_path / ".local-ai-hub" / "project.json"
    manifest.parent.mkdir()
    manifest.write_text('{"schema_version": 1}\n', encoding="utf-8")
    progress = manifest.parent / "agent-os" / "tasks" / "task.json"
    progress.parent.mkdir(parents=True)
    progress.write_text('{"phase": "planned"}\n', encoding="utf-8")
    tracker = RepoStateTracker({"rag": {"ignore_dirs": [".local-ai-hub"]}})
    baseline = tracker.fingerprint(str(tmp_path), force=True)["fingerprint"]
    progress.write_text('{"phase": "verifying"}\n', encoding="utf-8")
    runtime = manifest.parent / "local" / "intents" / "publication.json"
    runtime.parent.mkdir(parents=True)
    runtime.write_text('{"state": "published"}\n', encoding="utf-8")
    assert tracker.fingerprint(str(tmp_path), force=True)["fingerprint"] == baseline
    manifest.write_text('{"schema_version": 2}\n', encoding="utf-8")
    assert tracker.fingerprint(str(tmp_path), force=True)["fingerprint"] != baseline
