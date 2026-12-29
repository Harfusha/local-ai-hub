from pathlib import Path

import pytest

from local_ai_hub.agent_context import ContextCompiler
from local_ai_hub.agent_events import AgentStateStore


def test_scoped_links_do_not_invalidate_other_roots_or_legacy(tmp_path: Path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    compiler = ContextCompiler(AgentStateStore(tmp_path / "state.sqlite3"))
    legacy = compiler.link("legacy", "target", "modifies", path="src/file.py")
    first = compiler.link("a", "target", "modifies", path="src/file.py", root=str(a))
    second = compiler.link("b", "target", "modifies", path="src/file.py", root=str(b))

    assert compiler.invalidate(["src/file.py"], "rev", root=str(a)) == 1
    assert compiler.get_active_links("src/file.py", root=str(a)) == []
    assert [link.link_id for link in compiler.get_active_links("src/file.py", root=str(b))] == [second.link_id]
    assert [link.link_id for link in compiler.get_active_links("src/file.py")] == [legacy.link_id]
    assert compiler.invalidate(["src/file.py"], "legacy-rev") == 1
    assert [link.link_id for link in compiler.get_active_links("src/file.py", root=str(b))] == [second.link_id]
    assert first.path != second.path
    assert [link.link_id for link in compiler.get_active_links(second.path)] == [second.link_id]


def test_scoped_link_rejects_escape_and_invalidation_ignores_it(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    compiler = ContextCompiler(AgentStateStore(tmp_path / "state.sqlite3"))
    with pytest.raises(ValueError, match="inside root"):
        compiler.link("a", "target", "modifies", path="../outside.py", root=str(root))
    assert compiler.invalidate(["../outside.py"], root=str(root)) == 0
