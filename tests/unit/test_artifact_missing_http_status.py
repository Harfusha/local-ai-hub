from types import SimpleNamespace

import pytest

from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.http_api_post import HttpPostHelpersMixin
from local_ai_hub import http_server_proxy


@pytest.mark.parametrize("options", [
    {},
    {"binary": True},
    {"binary": True, "metadata_only": True},
    {"slices": [{"offset": 0, "max_chars": 10}]},
])
def test_missing_artifact_is_not_an_internal_error(tmp_path, monkeypatch, options):
    store = ArtifactStore(tmp_path)
    monkeypatch.setattr(http_server_proxy.services_module, "APP", SimpleNamespace(artifacts=store, config={}))

    class Handler(HttpPostHelpersMixin):
        def _send(self, status, payload):
            self.response = status, payload

    handler = Handler()
    handler._handle_post_artifact_get({"artifact_id": "art_" + "0" * 24, **options})
    status, payload = handler.response
    assert status == 404
    assert payload["success"] is False
    assert payload["terminal"] is True
    assert payload["retryable"] is False
