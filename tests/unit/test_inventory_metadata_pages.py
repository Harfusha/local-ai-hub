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
