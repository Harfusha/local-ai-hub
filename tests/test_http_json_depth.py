from types import SimpleNamespace

import pytest

from local_ai_hub.http_api_auth import HttpAuthorizationMixin
from local_ai_hub.http_server import RequestBodyError


@pytest.mark.parametrize("body", [b"[" * 10000 + b"]" * 10000, b"1" * 5000])
def test_http_json_decoder_limits_are_request_errors(body):
    handler = SimpleNamespace(
        headers={"Content-Type": "application/json"},
        _read_body=lambda **kwargs: body,
        _request_body_limit=lambda: len(body),
    )
    with pytest.raises(RequestBodyError, match="invalid JSON body"):
        HttpAuthorizationMixin._read_json(handler)
