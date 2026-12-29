import pytest

from tools.verify_release_assets import expected_assets, verify_assets


def test_release_assets_require_complete_exact_inventory(tmp_path):
    assets = expected_assets("8.2.1")
    assert len(assets) == 21
    for name in assets:
        (tmp_path / name).write_bytes(b"fixture")
    verify_assets(tmp_path, "8.2.1")
    missing = tmp_path / "wheel-mcp-smoke.json"
    missing.unlink()
    with pytest.raises(ValueError, match="missing=.*wheel-mcp-smoke"):
        verify_assets(tmp_path, "8.2.1")
    missing.write_bytes(b"fixture")
    (tmp_path / "unexpected.json").write_bytes(b"fixture")
    with pytest.raises(ValueError, match="unexpected=.*unexpected.json"):
        verify_assets(tmp_path, "8.2.1")


def test_release_assets_reject_empty_and_invalid_version(tmp_path):
    for name in expected_assets("8.2.1"):
        (tmp_path / name).write_bytes(b"fixture")
    (tmp_path / "LocalAIHub-Setup.exe").write_bytes(b"")
    with pytest.raises(ValueError, match="invalid=.*LocalAIHub-Setup"):
        verify_assets(tmp_path, "8.2.1")
    with pytest.raises(ValueError, match="Invalid release version"):
        expected_assets("../8.2.1")


@pytest.mark.parametrize("version", ["08.2.1", "8.02.1", "8.2.01", "８.2.1", None])
def test_release_assets_require_canonical_stable_version(version):
    with pytest.raises(ValueError, match="Invalid release version"):
        expected_assets(version)


def test_release_assets_reject_linked_inventory_directory(tmp_path):
    target = tmp_path / "assets"
    target.mkdir()
    for name in expected_assets("8.2.1"):
        (target / name).write_bytes(b"fixture")
    linked = tmp_path / "linked-assets"
    try:
        linked.symlink_to(target, target_is_directory=True)
    except (NotImplementedError, OSError):
        pytest.skip("directory symlinks are unavailable")

    with pytest.raises(ValueError, match="directory contains a link"):
        verify_assets(linked, "8.2.1")
