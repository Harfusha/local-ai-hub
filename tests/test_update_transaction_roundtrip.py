import pytest

from tools.update_transaction import REQUIRED_PAYLOAD_DIRECTORIES, replace_install_payload


@pytest.mark.parametrize("outcome", ["commit", "rollback", "rollback_blocked"])
def test_real_payload_swap_preserves_recovery_boundary(tmp_path, outcome):
    source, install = tmp_path / "source", tmp_path / "install"
    source.mkdir()
    install.mkdir()
    for name in REQUIRED_PAYLOAD_DIRECTORIES:
        for root, version in ((source, "new"), (install, "old")):
            directory = root / name
            directory.mkdir()
            value = "shared" if name in {"skills", "plugins"} else version
            (directory / "payload.txt").write_text(value, encoding="utf-8")
    (source / "version.txt").write_text("new", encoding="utf-8")
    (install / "version.txt").write_text("old", encoding="utf-8")
    config = source / "config.toml"
    config.write_text("new config", encoding="utf-8")
    (install / "config.toml").write_text("old config", encoding="utf-8")
    (install / "state").mkdir()
    (install / "state" / "user.txt").write_text("preserve", encoding="utf-8")
    events = []

    def assert_version(version):
        assert (install / "version.txt").read_text(encoding="utf-8") == version
        for name in REQUIRED_PAYLOAD_DIRECTORIES:
            value = "shared" if name in {"skills", "plugins"} else version
            assert (install / name / "payload.txt").read_text(encoding="utf-8") == value
        assert (install / "state" / "user.txt").read_text(encoding="utf-8") == "preserve"

    def stop():
        events.append("stop")
        return True, "stopped"

    def activate():
        events.append("activate")
        assert_version("new")
        return outcome == "commit", "activation result"

    def stop_new():
        events.append("stop_new")
        assert_version("new")
        return outcome != "rollback_blocked", "stop result"

    def restored():
        events.append("restored")
        assert_version("old")
        assert (install / "config.toml").read_text(encoding="utf-8") == "old config"

    ok, detail = replace_install_payload(
        source, install, config, ("version.txt",), before_commit=stop,
        after_swap=activate, before_rollback=stop_new, after_rollback=restored,
    )
    assert ok is (outcome == "commit"), detail
    stages = list(tmp_path.glob(".install.update-stage-*"))
    if outcome == "commit":
        assert events == ["stop", "activate"]
        assert_version("new")
        assert not stages
    elif outcome == "rollback":
        assert events == ["stop", "activate", "stop_new", "restored"]
        assert_version("old")
        assert not stages
    else:
        assert events == ["stop", "activate", "stop_new"]
        assert_version("new")
        assert "rollback blocked" in detail
        assert len(stages) == 1
        assert (stages[0] / "backup" / "version.txt").read_text(encoding="utf-8") == "old"


def test_staging_failure_does_not_restart_untouched_runtime(tmp_path, monkeypatch):
    from tools import update_transaction

    source, install = tmp_path / "source", tmp_path / "install"
    source.mkdir()
    install.mkdir()
    for name in REQUIRED_PAYLOAD_DIRECTORIES:
        (source / name).mkdir()
    config = source / "config.toml"
    config.write_text("config", encoding="utf-8")
    (install / "state.txt").write_text("preserve", encoding="utf-8")
    events = []

    def fail_copy(*args, **kwargs):
        raise OSError("staging failed")

    monkeypatch.setattr(update_transaction.shutil, "copytree", fail_copy)
    ok, detail = replace_install_payload(
        source, install, config, (), before_commit=lambda: (events.append("stop") or True, ""),
        after_rollback=lambda: events.append("restart"),
    )
    assert not ok and "staging failed" in detail
    assert events == []
    assert (install / "state.txt").read_text(encoding="utf-8") == "preserve"
