from local_ai_hub.external_tools import ExternalCodeIntelligence


def make_backend(tmp_path, monkeypatch, command):
    monkeypatch.setattr(ExternalCodeIntelligence, "_startup_preflight", lambda self: None)
    monkeypatch.setattr(ExternalCodeIntelligence, "_resolve_command", lambda self, backend: command)
    monkeypatch.setattr(ExternalCodeIntelligence, "refresh_discovery", lambda self: None)
    backend = ExternalCodeIntelligence({
        "setup": {"install_dir": str(tmp_path), "install_optional_tools": True},
        "code_intelligence": {"enabled": True, "serena_enabled": True},
    })
    def unexpected(*args, **kwargs):
        raise AssertionError("availability must not install or qualify packages")
    monkeypatch.setattr("local_ai_hub.external_tools.popen_managed", unexpected)
    monkeypatch.setattr("local_ai_hub.external_tools.subprocess.run", unexpected)
    return backend


def test_missing_serena_does_not_install_on_status_or_recovery(tmp_path, monkeypatch):
    backend = make_backend(tmp_path, monkeypatch, None)
    try:
        assert backend.backend_available("serena") is False
        monkeypatch.setattr(backend, "_needs_package_repair", lambda *args: True)
        assert backend._recover_backend("serena", str(tmp_path), ImportError("missing")) is False
        assert backend._backend_health["serena"]["state"] == "degraded"
    finally:
        backend.close()


def test_available_serena_does_not_require_a_package_pin(tmp_path, monkeypatch):
    backend = make_backend(tmp_path, monkeypatch, "serena")
    try:
        assert backend.backend_available("serena") is True
    finally:
        backend.close()
