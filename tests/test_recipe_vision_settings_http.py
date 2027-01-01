from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from local_ai_hub import http_server, state_paths
from local_ai_hub.recipe_vision_settings_http import handle_vision_settings


class _Handler:
    def __init__(self, *, run_id: str, local: bool = True):
        self.headers = {
            "X-LocalAI-Client": "desktop",
            "X-LocalAI-Cancel-On-Disconnect": "1",
            "X-LocalAI-Request-ID": run_id,
        }
        self._authorization_actor = "local" if local else "remote"
        self._journal_request_id = run_id
        self._journal_finished = False

    def _loopback_client(self):
        return True


def test_preview_requires_durable_explicit_local_operator_request(tmp_path, monkeypatch):
    run_id = "a" * 32
    config_path = tmp_path / "hub.toml"
    state = tmp_path / "state"
    app = SimpleNamespace(config={"_config_path": str(config_path)})
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *_args, **_kwargs: state)

    def preview(path, current_state, **request):
        assert path == config_path and current_state == state
        return {"status": "pending_activation", **request}

    monkeypatch.setattr("local_ai_hub.recipe_vision_activation.preview_vision_activation", preview)
    payload = {
        "action": "qualified_vision_settings",
        "confirm": True,
        "run_id": run_id,
        "valid_until": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
        "settings_action": "preview",
        "settings_request": {
            "expected_plan_sha256": "b" * 64,
            "stage_receipt_sha256": "c" * 64,
            "smoke_receipt_sha256": "d" * 64,
            "vram_budget_mib": 8192,
        },
    }

    result = handle_vision_settings(_Handler(run_id=run_id), payload)

    assert result["success"] is True
    assert result["status"] == "pending_activation"
    assert result["vram_budget_mib"] == 8192


def test_preview_rejects_nonlocal_actor(tmp_path):
    run_id = "e" * 32
    result = handle_vision_settings(
        _Handler(run_id=run_id, local=False),
        {"action": "qualified_vision_settings", "confirm": True},
    )

    assert result["status_code"] == 403
