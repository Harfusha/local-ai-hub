import json
from urllib import request
from urllib.error import HTTPError
from unittest.mock import Mock

import pytest

from tests.test_http_route_operation_acceptance import running_http_hub


def test_http_rejects_invalid_coord_waits_before_dispatch(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    wait = Mock()
    acquire = Mock()
    monkeypatch.setattr(app.services, "wait_for_event", wait)
    monkeypatch.setattr(app.services, "semaphore_acquire", acquire)
    for path in ("wait_for_event", "semaphore_acquire"):
        for timeout in (True, None, -1, 601, "60"):
            req = request.Request(base_url + "/api/coord/" + path,
                                  data=json.dumps({"timeout": timeout}).encode(),
                                  headers={"Content-Type": "application/json"}, method="POST")
            with pytest.raises(HTTPError) as error:
                request.urlopen(req, timeout=15)
            assert error.value.code == 400
            assert json.load(error.value)["operation_not_started"] is True
    wait.assert_not_called()
    acquire.assert_not_called()
