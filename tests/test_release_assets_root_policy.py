from pathlib import Path

import pytest

from tools.verify_release_assets import verify_assets


def test_release_assets_reject_linked_inventory_root_before_listing(tmp_path, monkeypatch):
    inventory = tmp_path / "linked-assets"
    inventory.mkdir()
    actual_is_symlink = Path.is_symlink

    def report_link(path: Path) -> bool:
        return path == inventory or actual_is_symlink(path)

    monkeypatch.setattr(Path, "is_symlink", report_link)
    with pytest.raises(ValueError, match="directory contains a link"):
        verify_assets(inventory, "8.2.1")
