import pytest

from local_ai_hub.client import HubClient
from local_ai_hub.config import load_config, load_mcp_config
from local_ai_hub import model_capability_matrix as matrix
from local_ai_hub.features import FeatureSet


@pytest.mark.parametrize("disabled", ["tasks", "local_models"])
def test_deferred_profile_respects_explicit_opt_out(disabled):
    features = FeatureSet({
        "hardware": {"profile": "high"},
        "_hardware": {"profile": "high", "inventory_deferred": True},
        "features": {disabled: False},
    })
    assert not features.tasks
    assert not features.has_any_model()
    assert not features.operation_enabled("local_ai_task", "review")


@pytest.mark.parametrize("profile", ["high", "auto"])
def test_transport_clients_do_not_load_historical_evaluations(tmp_path, monkeypatch, profile):
    config = tmp_path / "hub.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n'
        f'[server]\nstate_dir="{(tmp_path / "state").as_posix()}"\n'
        f'[hardware]\nprofile="{profile}"\n',
        encoding="utf-8",
    )
    calls = []

    def evidence(config):
        calls.append(config)
        return {}

    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware",
                        lambda *_: {"profile": "high", "inventory_deferred": True})
    monkeypatch.setattr(matrix, "load_capability_evidence", evidence)
    client = HubClient(config_path=str(config), auto_start=False)
    mcp_config = load_mcp_config(config)
    assert not calls
    assert client.config["_capability_evidence_path"] == mcp_config["_capability_evidence_path"]
    load_config(config, probe_hardware=False)
    assert len(calls) == 1


def test_host_hook_discovery_does_not_load_evaluations(tmp_path, monkeypatch):
    from local_ai_hub import config as config_module
    from local_ai_hub.repo_plan.host_hooks import _host_context_guidance

    config = tmp_path / "hub.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n'
        f'[server]\nstate_dir="{(tmp_path / "state").as_posix()}"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(matrix, "load_capability_evidence", lambda *_: pytest.fail("unexpected evaluation read"))
    monkeypatch.setattr(config_module, "load_config", lambda **kwargs: load_config(config, **kwargs))
    assert "Local AI Hub" in _host_context_guidance()
