import pytest

from local_ai_hub.diagnostics_export import _redact_config


@pytest.mark.parametrize("key", ["database_password_value", "serviceSecretValue", "proxyApiKeyValue"])
def test_secret_in_middle_of_config_key_is_redacted(key):
    assert _redact_config({"nested": {key: "private-value"}})["nested"][key] == "[REDACTED]"


def test_secret_in_middle_of_url_query_key_is_redacted():
    result = _redact_config("https://example.test/?service_secret_value=private-value&mode=read")
    assert "private-value" not in result
    assert "mode=read" in result
