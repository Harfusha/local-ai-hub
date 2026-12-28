from contextlib import nullcontext

import pytest

from tools import setup


@pytest.mark.parametrize(
    ("expected", "installed", "owner", "error"),
    [
        (None, "install-a", "install-a", "installation identity is unverified"),
        ("install-a", "install-b", "install-a", "installation identity changed"),
        ("install-a", "install-a", None, "state ownership is unverified"),
        ("install-a", "install-a", "install-b", "state ownership is unverified"),
        ("install-a", "install-a", "install-a", None),
    ],
)
def test_previous_service_requires_matching_restored_identity(
    tmp_path, monkeypatch, expected, installed, owner, error,
):
    lease_calls = []

    def lease(path):
        lease_calls.append(path)
        return nullcontext()

    monkeypatch.setattr(setup, "state_directory_lease", lease)
    monkeypatch.setattr(setup, "read_install_identity", lambda path: installed)
    monkeypatch.setattr(setup, "read_state_owner_identity", lambda path: owner)
    install, state = tmp_path / "install", tmp_path / "state"
    if error:
        with pytest.raises(setup.InstallIdentityError, match=error):
            setup.verify_previous_service_owner(install, state, expected)
    else:
        setup.verify_previous_service_owner(install, state, expected)
    assert lease_calls == ([] if expected is None else [state])
