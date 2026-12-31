from tools.desktop import HubControl


class _Client:
    def __init__(self, training_status):
        self.training_status = training_status
        self.calls = []

    def get(self, path, **kwargs):
        self.calls.append((path, kwargs))
        if path != "/api/model-training/status":
            return {"success": True, "loaded_models": []}
        return self.training_status

    def close(self):
        pass


def _read(monkeypatch, status):
    client = _Client(status)
    control = HubControl()
    monkeypatch.setattr(control, "_client", lambda: client)
    monkeypatch.setattr(control, "_reachable", lambda _client: True)
    return control.read("Models & search"), client


def test_model_overview_reads_training_status_with_light_request(monkeypatch):
    status = {
        "success": True,
        "storage_status": "available",
        "decision_artifacts": {"status": "training_only_not_qualified"},
    }

    data, client = _read(monkeypatch, status)

    assert data["model_training_status"] == status
    assert client.calls[-1] == (
        "/api/model-training/status",
        {"timeout": 1.5, "requires_heavy_work": False},
    )


def test_model_overview_redacts_malformed_or_unknown_training_status(monkeypatch):
    for status in (
        {"success": False, "error": "private detail", "path": "C:/private/data"},
        {"success": True, "storage_status": "available", "outcome_unknown": True},
    ):
        data, _client = _read(monkeypatch, status)
        assert data["model_training_status"] == {
            "success": False,
            "storage_status": "unavailable",
        }
