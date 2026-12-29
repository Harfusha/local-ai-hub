from pathlib import Path

import pytest

from tools.verify_release_assets import verify_assets


@pytest.mark.parametrize("link_kind", ["symlink", "junction"])
def test_release_assets_reject_linked_ancestor_before_listing(
    tmp_path, monkeypatch, link_kind
):
    ancestor = tmp_path / "release-parent"
    inventory = ancestor / "assets"
    inventory.mkdir(parents=True)

    def reject_listing(_path: Path):
        raise AssertionError("linked inventory was listed")

    monkeypatch.setattr(Path, "iterdir", reject_listing)
    if link_kind == "symlink":
        monkeypatch.setattr(Path, "is_symlink", lambda path: path == ancestor)
    else:
        monkeypatch.setattr(
            Path,
            "is_junction",
            lambda path: path == ancestor,
            raising=False,
        )

    with pytest.raises(ValueError, match="directory contains a link"):
        verify_assets(inventory, "8.2.1")


def test_release_assets_reject_linked_child_entry(monkeypatch, tmp_path):
    inventory = tmp_path / "assets"
    inventory.mkdir()
    linked_entry = inventory / "linked-entry"
    linked_entry.write_text("payload", encoding="utf-8")
    actual_is_symlink = Path.is_symlink

    def report_link(path: Path) -> bool:
        return path == linked_entry or actual_is_symlink(path)

    monkeypatch.setattr(Path, "is_symlink", report_link)

    with pytest.raises(ValueError, match=r"invalid=\['linked-entry'\]"):
        verify_assets(inventory, "8.2.1")
