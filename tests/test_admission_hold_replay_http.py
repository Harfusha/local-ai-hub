import json
import http.client
from urllib import request
from urllib.error import HTTPError
from urllib.parse import urlsplit

import pytest

from local_ai_hub import http_server
from tests.test_http_route_operation_acceptance import running_http_hub


@pytest.mark.parametrize("end_hold", ["release", "expire"])
def test_replayed_hold_cannot_claim_expired_ownership(running_http_hub, end_hold, monkeypatch):
    base, app = running_http_hub

    def post(payload, request_id):
        req = request.Request(base + "/api/preprocess", data=json.dumps(payload).encode(),
                              headers={"Content-Type": "application/json", "X-LocalAI-Request-ID": request_id})
        try:
            response = request.urlopen(req, timeout=10)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)

    payload = {"action": "hold_admissions", "ttl_seconds": 60}
    status, acquired = post(payload, "hold-replay-fixture")
    assert status == 200 and acquired["held"]
    assert post(payload, "hold-replay-fixture")[1]["hold_id"] == acquired["hold_id"]
    # Non-loopback peers are rejected at the listener before HTTP dispatch.
    with monkeypatch.context() as patch:
        patch.setattr(http_server, "_is_loopback_client_address", lambda _address: False)
        conn = http.client.HTTPConnection("127.0.0.1", urlsplit(base).port, timeout=5)
        try:
            with pytest.raises((OSError, http.client.HTTPException)):
                conn.request("POST", "/api/preprocess", body=b"", headers={"X-LocalAI-Request-ID": "hold-replay-fixture"})
                conn.getresponse()
        finally:
            conn.close()
    if end_hold == "release":
        assert post({"action": "release_admissions", "hold_id": acquired["hold_id"]}, "release-replay-fixture")[0] == 200
    else:
        hold = app.preprocessor.background_admission_hold
        with hold._lock:
            hold._expires = 0
    status, replay = post(payload, "hold-replay-fixture")
    assert status == 409 and replay["error_code"] == "background_hold_no_longer_owned", replay
    assert not app.preprocessor.background_admission_hold.active()
    status, newer = post(payload, "hold-new-owner-fixture")
    assert status == 200 and newer["hold_id"] != acquired["hold_id"]
    assert post(payload, "hold-replay-fixture")[0] == 409
    assert app.preprocessor.background_admission_hold.owned_status(newer["hold_id"])
    assert post({"action": "release_admissions", "hold_id": newer["hold_id"]}, "release-new-fixture")[0] == 200
