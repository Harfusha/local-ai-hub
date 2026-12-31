import shutil
import subprocess

import pytest

from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("git", [False, True])
def test_metadata_pages_are_sorted_bounded_and_cover_tree(tmp_path, git):
    if git and not shutil.which("git"):
        pytest.skip("Git unavailable")
    if git:
        subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    for name in ("z.py", "a.py", "b/one.py", "b/two.py", "é.py"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
    if git:
        subprocess.run(["git", "add", "--", "."], cwd=tmp_path, check=True)
        subprocess.run([
            "git", "-c", "user.name=Inventory Test", "-c", "user.email=inventory@example.invalid",
            "commit", "--quiet", "-m", "initial",
        ], cwd=tmp_path, check=True)
    tools = RepositoryTools({"search": {"prefer_git_files": git, "max_files": 2}})
    after = ""
    paths = []
    for _ in range(4):
        page = tools.file_inventory_metadata_page(str(tmp_path), after_path=after)
        assert page["page_valid"]
        assert len(page["files"]) <= 2
        paths.extend(item["path"] for item in page["files"])
        if page["complete"]:
            break
        assert page["next_path"] > after
        after = page["next_path"]
    assert paths == sorted(("z.py", "a.py", "b/one.py", "b/two.py", "é.py"))


def test_metadata_cursor_rejects_unsafe_values(tmp_path):
    tools = RepositoryTools({})
    for cursor in ("../x", "/x", "a\\b", "a//b", "\x00"):
        assert not tools.file_inventory_metadata_page(str(tmp_path), after_path=cursor)["success"]


def test_metadata_page_does_not_certify_oversized_file(tmp_path):
    (tmp_path / "large.py").write_text("abc", encoding="utf-8")
    tools = RepositoryTools({"search": {"prefer_git_files": False}})
    tools.max_file_bytes = 1
    page = tools.file_inventory_metadata_page(str(tmp_path))
    assert page["page_valid"] and not page["complete"]
    assert "oversized_file" in page["inventory_status"]["reasons"]


@pytest.mark.skipif(not shutil.which("git"), reason="Git unavailable")
def test_git_metadata_pages_bound_safety_checks_and_keep_late_names(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    for name in ("a.py", "c.py", "e.py", *(f"z{i:03}.py" for i in range(80))):
        (tmp_path / name).write_bytes(b"x")
    subprocess.run(["git", "add", "--", "."], cwd=tmp_path, check=True)
    subprocess.run([
        "git", "-c", "user.name=Inventory Test", "-c", "user.email=inventory@example.invalid",
        "commit", "--quiet", "-m", "initial",
    ], cwd=tmp_path, check=True)
    # Tracked and untracked runs are not globally sorted. A later name
    # can displace an earlier candidate even after the page fills.
    for name in ("b.py", "d.py"):
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / "z040.py").write_bytes(b"x" * 32)
    tools = RepositoryTools({"search": {"prefer_git_files": True, "max_files": 2}})
    tools.max_file_bytes = 16
    checked = []
    safe = tools._resolve_inventory_path_safe_with_stat

    def record(base, path, **kwargs):
        checked.append(path.relative_to(base).as_posix())
        return safe(base, path, **kwargs)

    monkeypatch.setattr(tools, "_resolve_inventory_path_safe_with_stat", record)
    first = tools.file_inventory_metadata_page(str(tmp_path))
    assert first["page_valid"] and not first["complete"]
    assert [row["path"] for row in first["files"]] == ["a.py", "b.py"]
    assert "a.py" in checked and "b.py" in checked
    assert "z040.py" not in checked
    assert len(checked) < 30

    pages = [first]
    while pages[-1]["next_path"]:
        page = tools.file_inventory_metadata_page(str(tmp_path), after_path=pages[-1]["next_path"])
        assert page["page_valid"]
        pages.append(page)
        assert len(pages) < 50
    names = [row["path"] for page in pages for row in page["files"]]
    expected = ["a.py", "b.py", "c.py", "d.py", "e.py"] + [
        f"z{i:03}.py" for i in range(80) if i != 40
    ]
    assert names == expected
    assert any("oversized_file" in page["inventory_status"]["reasons"] for page in pages)


@pytest.mark.skipif(not shutil.which("git"), reason="Git unavailable")
def test_deferred_paths_still_count_toward_raw_scan_limit(tmp_path, monkeypatch):
    from local_ai_hub import repo_tools_inventory

    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    for name in ("a.py", "b.py", "c.py", "d.py", "e.py"):
        (tmp_path / name).write_bytes(b"x")
    monkeypatch.setattr(repo_tools_inventory, "MAX_EXACT_GIT_PATHS", 4)
    page = RepositoryTools({}).file_inventory_metadata_page(str(tmp_path), page_size=2)
    assert not page["page_valid"] and not page["complete"] and page["next_path"] is None
    assert "inventory_raw_scan_limit" in page["inventory_status"]["reasons"]


@pytest.mark.skipif(not shutil.which("git"), reason="Git unavailable")
def test_git_metadata_pages_reuse_one_bounded_fresh_snapshot(tmp_path, monkeypatch):
    from local_ai_hub import repo_tools_inventory

    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    for index in range(8):
        (tmp_path / f"file-{index:02}.py").write_bytes(b"x")
    subprocess.run(["git", "add", "--", "."], cwd=tmp_path, check=True)
    subprocess.run([
        "git", "-c", "user.name=Inventory Test", "-c", "user.email=inventory@example.invalid",
        "commit", "--quiet", "-m", "initial",
    ], cwd=tmp_path, check=True)

    monkeypatch.setattr(repo_tools_inventory, "MAX_EXACT_GIT_PATHS", 10)
    monkeypatch.setattr(repo_tools_inventory, "MAX_EXACT_GIT_PATH_BYTES", 4096)
    real_popen = repo_tools_inventory.popen_managed
    raw_scans = []

    def count_raw_scans(command, *args, **kwargs):
        if isinstance(command, (list, tuple)) and "ls-files" in command:
            raw_scans.append(tuple(command))
        return real_popen(command, *args, **kwargs)

    monkeypatch.setattr(repo_tools_inventory, "popen_managed", count_raw_scans)
    tools = RepositoryTools({"search": {"prefer_git_files": True, "max_files": 3}})
    after = ""
    names = []
    for _ in range(4):
        page = tools.file_inventory_metadata_page(str(tmp_path), after_path=after)
        assert page["page_valid"]
        names.extend(row["path"] for row in page["files"])
        if page["complete"]:
            break
        assert page["next_path"] > after
        after = page["next_path"]
    assert names == [f"file-{index:02}.py" for index in range(8)]
    assert len(raw_scans) == 1


@pytest.mark.skipif(not shutil.which("git"), reason="Git unavailable")
def test_git_metadata_page_cursor_fails_closed_after_git_status_or_head_change(tmp_path):
    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    for name in ("a.py", "b.py", "c.py", "d.py"):
        (tmp_path / name).write_bytes(b"x")
    subprocess.run(["git", "add", "--", "."], cwd=tmp_path, check=True)
    subprocess.run([
        "git", "-c", "user.name=Inventory Test", "-c", "user.email=inventory@example.invalid",
        "commit", "--quiet", "-m", "initial",
    ], cwd=tmp_path, check=True)
    tools = RepositoryTools({"search": {"prefer_git_files": True, "max_files": 2}})

    first = tools.file_inventory_metadata_page(str(tmp_path))
    assert first["page_valid"] and first["next_path"] == "b.py"
    (tmp_path / "aa.py").write_bytes(b"x")
    stale_status_page = tools.file_inventory_metadata_page(str(tmp_path), after_path=first["next_path"])
    assert not stale_status_page["page_valid"]
    assert "inventory_changed" in stale_status_page["inventory_status"]["reasons"]

    refreshed = tools.file_inventory_metadata_page(str(tmp_path))
    assert refreshed["page_valid"] and refreshed["next_path"]
    (tmp_path / "zz.py").write_bytes(b"x")
    subprocess.run(["git", "add", "--", "zz.py"], cwd=tmp_path, check=True)
    subprocess.run([
        "git", "-c", "user.name=Inventory Test", "-c", "user.email=inventory@example.invalid",
        "commit", "--quiet", "-m", "head change",
    ], cwd=tmp_path, check=True)
    stale_head_page = tools.file_inventory_metadata_page(str(tmp_path), after_path=refreshed["next_path"])
    assert not stale_head_page["page_valid"]
    assert "inventory_changed" in stale_head_page["inventory_status"]["reasons"]

    restarted = []
    after = ""
    for _ in range(4):
        page = tools.file_inventory_metadata_page(str(tmp_path), after_path=after)
        assert page["page_valid"]
        restarted.extend(row["path"] for row in page["files"])
        if page["complete"]:
            break
        after = page["next_path"]
    assert restarted == ["a.py", "aa.py", "b.py", "c.py", "d.py", "zz.py"]


@pytest.mark.parametrize("git", [False, True])
def test_archived_paths_do_not_fill_metadata_page(tmp_path, git):
    if git:
        if not shutil.which("git"):
            pytest.skip("Git unavailable")
        subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    for name in ("docs/integration/archive/a.py", "docs/integration/archive/b.py", "only.py"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    if git:
        subprocess.run(["git", "add", "--", "."], cwd=tmp_path, check=True)
        subprocess.run([
            "git", "-c", "user.name=Inventory Test", "-c", "user.email=inventory@example.invalid",
            "commit", "--quiet", "-m", "initial",
        ], cwd=tmp_path, check=True)
    tools = RepositoryTools({"search": {"prefer_git_files": git, "max_files": 2}})
    page = tools.file_inventory_metadata_page(str(tmp_path))
    assert page["page_valid"] and page["complete"]
    assert [row["path"] for row in page["files"]] == ["only.py"]
    assert not page["next_path"]
