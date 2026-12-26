from local_ai_hub.code_index import CodeIndex
from local_ai_hub.repo_tools import RepositoryTools


def test_symbol_and_directory_scopes_are_literal(tmp_path):
    root = tmp_path / "repo"
    for folder, source in (
        ("pkg_one", "def foo_bar():\n    return 1\n"),
        ("pkgXone", "def fooXbar():\n    return 2\n"),
        ("other", "def foo_bar_extra():\n    return 3\n"),
    ):
        (root / folder).mkdir(parents=True)
        (root / folder / "module.py").write_text(source, encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(config, RepositoryTools(config))
    assert index.update_files_batch(str(root), ["pkg_one/module.py", "pkgXone/module.py", "other/module.py"])["success"]
    result = index.find_symbol(str(root), "foo_bar", relative_path="pkg_one", substring_matching=True)
    assert [s["name"] for s in result["symbols"]] == ["foo_bar"]
    result = index.find_symbol(str(root), "foo_bar", substring_matching=True)
    assert {s["name"] for s in result["symbols"]} == {"foo_bar", "foo_bar_extra"}
    assert index.find_declaration(str(root), "foo_bar")["declaration"]["name"] == "foo_bar"
    assert index.find_declaration(str(root), "foo")["success"] is False
    assert index.find_symbol(str(root), "foo_bar", relative_path="../other")["success"] is False
    assert len(index.find_symbol(str(root), "*", substring_matching=True)["symbols"]) == 3
    page = index.find_symbol(str(root), "*", limit=1)
    assert page["has_more"] and page["truncated"] and len(page["symbols"]) == 1
    assert not index.find_symbol(str(root), "*", limit=-1)["success"]


def test_declaration_does_not_return_body_from_changed_source(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "module.py"
    source.write_text("def example():\n    return 1\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(config, RepositoryTools(config))
    assert index.update_files_batch(str(root), ["module.py"])["success"]
    assert index.find_declaration(str(root), "example")["success"]
    source.write_text("def another():\n    return 2\n", encoding="utf-8")
    result = index.find_symbol(str(root), "example", include_body=True)
    assert result["symbols"][0]["body_status"] == "stale_or_unavailable"
    assert result["symbols"][0]["body"] == ""
    assert index.find_declaration(str(root), "example")["error_code"] == "declaration_stale"
