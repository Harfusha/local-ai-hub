import pytest

from tools.update_transaction import REQUIRED_PAYLOAD_DIRECTORIES, replace_install_payload


@pytest.mark.parametrize("filename", ["version.txt", "../version.txt", r"..\version.txt", "file:stream"])
def test_update_rejects_missing_or_unsafe_requested_file_before_stopping(tmp_path, filename):
    tmp_path = tmp_path.resolve()
    source, install = tmp_path / "source", tmp_path / "install"
    source.mkdir()
    install.mkdir()
    for name in REQUIRED_PAYLOAD_DIRECTORIES:
        (source / name).mkdir()
    (install / "version.txt").write_text("old", encoding="utf-8")
    config = tmp_path / "config.toml"
    config.write_text("config", encoding="utf-8")
    stopped = []

    success, detail = replace_install_payload(
        source, install, config, (filename,),
        before_commit=lambda: (stopped.append(True) or True, ""),
    )

    assert not success
    assert "payload" in detail
    assert not stopped
    assert (install / "version.txt").read_text(encoding="utf-8") == "old"
    assert not list(tmp_path.glob(".install.update-stage-*"))


def test_missing_config_blocks_update_before_runtime_stop(tmp_path):
    root = tmp_path.resolve()
    source, install = root / "source", root / "install"
    source.mkdir()
    install.mkdir()
    for name in REQUIRED_PAYLOAD_DIRECTORIES:
        (source / name).mkdir()
    (install / "config.toml").write_text("old", encoding="utf-8")
    stopped = []
    success, detail = replace_install_payload(
        source, install, root / "missing.toml", (),
        before_commit=lambda: (stopped.append(True) or True, ""),
    )
    assert not success and "config source" in detail
    assert not stopped
    assert (install / "config.toml").read_text(encoding="utf-8") == "old"
    assert not list(root.glob(".install.update-stage-*"))
