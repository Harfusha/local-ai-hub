import json

import pytest

from tools.recipe_discovery import _nomic_settings


def test_nomic_cli_requires_write_authorization_and_revalidates(tmp_path, monkeypatch):
    from local_ai_hub import recipe_stock_activation_evidence as evidence

    request = {"action": "apply", "verify_local_files": True, "qualified_version": "v",
               "install_receipt_sha256": "i", "expected_plan_sha256": "p",
               "expected_projection_sha256": "s", "url": "http://127.0.0.1:1234"}
    path = tmp_path / "request.json"
    path.write_text(json.dumps(request), encoding="utf-8")
    calls = []
    monkeypatch.setattr(evidence, "apply_owned_nomic_cpu_config",
                        lambda *a, **k: calls.append((a, k)) or {"runtime_active": False})
    args = (str(path), str(tmp_path / "hub.toml"), str(tmp_path), ["key"])
    with pytest.raises(ValueError, match="authorization_required"):
        _nomic_settings(*args, False)
    assert not calls
    assert _nomic_settings(*args, True)["runtime_active"] is False
    assert calls[0][1]["settings_write_authorized"] is True
    assert calls[0][1]["trusted_public_keys"] == ("key",)
    assert "verify_local_files" not in calls[0][1]


def test_nomic_cli_rejects_unverified_preview(tmp_path):
    path = tmp_path / "request.json"
    path.write_text('{"action":"preview","verify_local_files":false}', encoding="utf-8")
    with pytest.raises(ValueError, match="request_invalid"):
        _nomic_settings(str(path), str(tmp_path / "hub.toml"), str(tmp_path), [], False)
