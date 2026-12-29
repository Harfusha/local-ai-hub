"""Verify runtime source identity independently of version and install ID."""
from types import SimpleNamespace

import pytest

from local_ai_hub.runtime_source_identity import package_source_fingerprint
from tools import update_install


@pytest.mark.parametrize("restoring", [False, True], ids=["candidate-reports-replacement", "rollback-reports-original"])
def test_ready_rejects_source_swap_even_with_correct_version_and_install_id(tmp_path, monkeypatch, restoring):
    package = tmp_path / "src" / "local_ai_hub"
    package.mkdir(parents=True)
    source = package / "__init__.py"
    source.write_bytes(b"BUILD = 1\n")
    original = package_source_fingerprint(package)
    (tmp_path / "config.toml").write_text("", encoding="utf-8")
    identity = SimpleNamespace(install_id="fixture-install")
    version = "8.2.1"
    monkeypatch.setattr(update_install, "read_install_identity", lambda _: identity)
    monkeypatch.setattr(update_install, "_wait_for_rebind", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(update_install, "run", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(update_install, "_restored_listener_owned", lambda *_args: pytest.fail(
        "listener ownership cannot substitute for a mismatched reported fingerprint"
    ))

    def ready(route, **_kwargs):
        assert route == "/ready"
        source.write_bytes(b"BUILD = 2\n")
        replacement = package_source_fingerprint(package)
        assert replacement != original
        # A candidate must match the pre-launch bytes even if disk and process
        # agree now. A restored process must match the current restored bytes.
        return {
            "ready": True, "install_id": identity.install_id, "version": version,
            "runtime_source_sha256": original if restoring else replacement,
        }

    client = SimpleNamespace(get=ready, close=lambda: None)
    monkeypatch.setattr(update_install, "HubClient", lambda **_kwargs: client)
    with pytest.raises(RuntimeError, match="service did not report readiness"):
        update_install.start_service(tmp_path, tmp_path / "python", version, restoring=restoring)
    assert source.read_bytes() == b"BUILD = 2\n"
