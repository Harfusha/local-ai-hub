import os

import pytest

from tools import install_ownership as ownership


def test_install_roundtrip_preserves_modified_external_file(tmp_path):
    install = tmp_path / "install"
    install.mkdir()
    target = tmp_path / "agent.toml"
    initial = b"managed = true\r\n"
    target.write_bytes(initial)
    ownership.write_install_manifest(install, ["bin/hub"])
    ownership.record_external_file(install, target, initial)
    before = ownership.read_install_manifest(install)
    ownership.write_install_manifest(install, ["bin/hub", "bin/helper"])
    repaired = ownership.read_install_manifest(install)
    assert repaired["install_id"] == before["install_id"]
    assert repaired["external_ownership"] == before["external_ownership"]
    ownership.assert_external_file_writable(install, target, target.read_bytes())

    changed = initial + b"user = true\r\n"
    target.write_bytes(changed)
    with pytest.raises(ValueError, match="was edited"):
        ownership.assert_external_file_writable(install, target, target.read_bytes())
    assert ownership.read_install_manifest(install) == repaired
    assert target.read_bytes() == changed


@pytest.mark.skipif(os.name != "nt", reason="Windows directory junction")
def test_install_roundtrip_rejects_replaced_external_parent(tmp_path):
    import _winapi

    install = tmp_path / "install"
    install.mkdir()
    agent = tmp_path / "agent"
    agent.mkdir()
    target = agent / "agent.toml"
    original = b"managed = true\r\n"
    target.write_bytes(original)
    ownership.write_install_manifest(install)
    ownership.record_external_file(install, target, original)
    saved = ownership.read_install_manifest(install)

    outside = tmp_path / "other"
    outside.mkdir()
    other = outside / target.name
    other.write_bytes(original)
    agent.rename(tmp_path / "previous")
    _winapi.CreateJunction(str(outside), str(agent))
    try:
        assert target.samefile(other)
        with pytest.raises(ValueError, match="reparse"):
            ownership.assert_external_file_writable(install, target, original)
        with pytest.raises(ValueError, match="reparse"):
            ownership.record_external_file(install, target, b"new")
        with pytest.raises(ValueError, match="reparse"):
            ownership.assert_external_block_writable(
                install, agent / "new.txt", owner_marker={"begin": "start", "end": "stop"},
                current_block=None,
            )
        assert ownership.read_install_manifest(install) == saved
        assert other.read_bytes() == original
        assert (tmp_path / "previous" / target.name).read_bytes() == original
    finally:
        agent.rmdir()
