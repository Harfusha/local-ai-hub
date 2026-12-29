"""Windows project status after a missing root becomes a real junction."""

import os
import stat

import pytest

from test_project_missing_root_security import (
    _mark_root_missing,
    _preprocessor,
    _project_rows,
    _status_surfaces,
)


@pytest.mark.skipif(os.name != "nt", reason="Requires a Windows directory junction")
def test_missing_root_replaced_by_junction_hidden_from_http_and_mcp(tmp_path, monkeypatch):
    import _winapi

    root = tmp_path / "registered"
    root.mkdir()
    target = tmp_path / "outside-target"
    target.mkdir()
    marker = target / "marker.txt"
    marker.write_bytes(b"untouched")
    config, pre = _preprocessor(tmp_path, root)
    try:
        # The temporary project has no sibling worktrees. Avoid launching Git during registration.
        monkeypatch.setattr(pre, "_related_worktrees", lambda root: [])
        registered_root = _mark_root_missing(pre, root)
        with _status_surfaces(monkeypatch, config, pre) as (_, client):
            for result in _project_rows(client):
                assert [row["root"] for row in result["projects"]] == [registered_root]
                assert result["total_projects"] == 1

            _winapi.CreateJunction(str(target), str(root))
            try:
                assert root.lstat().st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
                assert root.samefile(target)
                for result in _project_rows(client):
                    assert result["projects"] == []
                    assert result["total_projects"] == 0
            finally:
                root.rmdir()  # Remove only the junction, never recurse into its target.
            assert marker.read_bytes() == b"untouched"
    finally:
        pre.close()
