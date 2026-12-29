from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from local_ai_hub import config, http_server
from local_ai_hub.http_admin import _save_settings_with_revision
from local_ai_hub.operator_settings_contracts import operator_settings_provenance


def test_settings_provenance_has_stable_operator_order():
    settings = {
        "hardware": {"profile": "auto"},
        "telemetry": {"mode": "minimal"},
        "features": {"tasks": True, "repo": False},
        "preprocessing": {"enabled": True},
        "code_intelligence": {"enabled": True, "serena_enabled": False},
    }
    result = operator_settings_provenance(
        defaults=settings, user={}, runtime={}, effective=settings,
    )
    keys = [entry["key"] for entry in result["entries"]]
    assert keys[:2] == ["hardware.profile", "telemetry.mode"]
    assert keys[2:] == sorted(keys[2:])


@pytest.mark.parametrize("reset", [False, True])
def test_settings_response_revision_belongs_to_its_own_write(tmp_path, monkeypatch, reset):
    config_path = str(tmp_path / "config.toml")
    config.save_runtime_overrides(config_path, {"hardware": {"profile": "auto"}})
    attempted, finished = Event(), Event()
    actual_revision = config.runtime_override_revision
    observed = []

    def competing_write():
        attempted.set()
        config.save_runtime_overrides(config_path, {"hardware": {"profile": "high"}})
        finished.set()

    with ThreadPoolExecutor(max_workers=1) as pool:
        # Start the competing writer at the commit boundary, including resets
        # which should never reopen the file to compute a revision.
        future = []

        def coordinated_save(path, patch, **kwargs):
            saved = config.save_runtime_overrides(path, patch, **kwargs)
            future.append(pool.submit(competing_write))
            assert attempted.wait(5)
            assert not finished.wait(0.1)
            observed.append(actual_revision(path))
            return saved

        monkeypatch.setattr(http_server, "save_runtime_overrides", coordinated_save)
        if reset:
            monkeypatch.setattr(
                http_server, "runtime_override_revision",
                lambda _: pytest.fail("reset must not reread after unlink"),
            )
        _, revision = _save_settings_with_revision(
            config_path, {"hardware": {"profile": "cpu"}}, reset=reset,
        )
        future[0].result(timeout=5)
    assert revision == observed[0]
    assert revision != actual_revision(config_path)
