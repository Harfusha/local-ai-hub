import shutil
import subprocess

import pytest

from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("engine", ["ripgrep", "git-grep"])
def test_literal_search_does_not_spend_its_limit_on_word_prefixes(tmp_path, engine):
    executable = shutil.which("rg" if engine == "ripgrep" else "git")
    if not executable:
        pytest.skip(f"{engine} unavailable")
    if engine == "git-grep":
        subprocess.run([executable, "init", "-q", str(tmp_path)], check=True)
    source = tmp_path / "source.py"
    source.write_text("# xborder-top\n" * 40 + "# border-top\n", encoding="utf-8")
    tools = RepositoryTools({"search": {
        "use_ripgrep_if_available": engine == "ripgrep",
        "use_git_grep_if_available": engine == "git-grep",
    }})
    tools._rg = executable if engine == "ripgrep" else None
    result = tools.search(str(tmp_path), "border-top")
    assert result["success"]
    assert result["engine"] == engine
    assert [hit["end_line"] for hit in result["results"]] == [41]
