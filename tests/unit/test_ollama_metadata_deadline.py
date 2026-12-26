import time

import pytest

from local_ai_hub.http_ollama_compat import ps_response, show_response


@pytest.mark.parametrize("timeout", [0, -1])
def test_expired_metadata_budget_never_dispatches(timeout):
    class Runtime:
        def loaded_model_inventory(self, **kwargs):
            pytest.fail("expired inventory dispatched")

        def request(self, *args, **kwargs):
            pytest.fail("expired metadata dispatched")

    assert ps_response(Runtime(), timeout_seconds=timeout)[0] == 503
    assert show_response(Runtime(), "example", timeout_seconds=timeout)[0] == 503


def test_late_inventory_and_metadata_are_not_reported_complete():
    class Runtime:
        def loaded_model_inventory(self, **kwargs):
            time.sleep(0.06)
            return {"complete": True, "models": []}

        def request(self, *args, **kwargs):
            time.sleep(0.06)
            return {"details": {"family": "test"}}

    assert ps_response(Runtime(), timeout_seconds=0.005)[0] == 503
    assert show_response(Runtime(), "example", timeout_seconds=0.005)[0] == 503
