"""Snapshot cache budget includes Python line objects."""

from local_ai_hub.repo_tools import RepositoryTools


def test_snapshot_cache_evicts_newline_heavy_source(tmp_path):
    tools = RepositoryTools({"server": {"state_dir": str(tmp_path / "state")}})
    tools.snapshot_max_bytes = 1024
    small = tmp_path / "small.py"
    large = tmp_path / "large.py"
    small.write_text("x = 1\n", encoding="utf-8")
    large.write_text("".join(f"{i}\n" for i in range(250)), encoding="utf-8")
    digest, lines = tools._read_snapshot(small)
    assert digest and lines == ["x = 1"]
    digest, lines = tools._read_snapshot(large)
    assert digest and len(lines) == 250
    assert str(large) not in tools._snapshots
    assert tools._snapshot_bytes <= tools.snapshot_max_bytes
