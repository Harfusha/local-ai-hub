import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from local_ai_hub import embeddings, nomic_candidate_execution, nomic_shadow_producer, service_repository
from tests import test_nomic_shadow_api as api


@pytest.mark.parametrize("stop", ["cancel", "expiry"])
def test_registry_read_stop_prevents_owner_dispatch(monkeypatch, stop):
    fixture = api.ShadowServiceTests()
    service = fixture._service({"status": "verified", "count": 0, "receipts": []})
    cancel = threading.Event()
    clock = SimpleNamespace(now=100.0)
    clock.monotonic = lambda: clock.now
    monkeypatch.setattr(service_repository, "time", clock)
    read = service.preprocessor._read_connection
    deadlines = []

    def interrupted_read(*, deadline):
        deadlines.append(deadline)
        con = read(deadline=deadline)
        if len(deadlines) == 3:
            if stop == "cancel":
                cancel.set()
            else:
                clock.now += 13.0
        return con

    service.preprocessor._read_connection = interrupted_read
    with patch.object(service_repository, "current_execution_budget", return_value=object()), \
         patch.object(embeddings, "EmbeddingModel", api.ShadowServiceTests._Owner), \
         patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate") as run:
        result = service.prepare_nomic_shadow_index_candidate(
            api.WORKSPACE, "cpu", api.RUN_ID, api.expiry(), wait_timeout=12.0, cancel_event=cancel,
        )
    assert deadlines == [101.0] * 3
    run.assert_not_called()
    assert result["error_code"] == ("nomic_shadow_cancelled" if stop == "cancel" else "nomic_shadow_request_expired")
    assert result["operation_not_started"] is True
    assert result["activation_allowed"] is False


def test_registration_replaced_during_owner_wait_prevents_producer():
    fixture = api.ShadowServiceTests()
    rows = [{"root": "C:/project", "workspace": api.WORKSPACE, "registered_at": 1.0}]
    service = fixture._service({"status": "verified", "count": 0, "receipts": []}, project_rows=rows)

    def run_owner(owner, *, callback, **kwargs):
        rows[0]["registered_at"] = 2.0
        return callback(owner, deadline=200.0, should_stop=lambda: False)

    with patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", side_effect=run_owner), \
         patch.object(nomic_shadow_producer, "produce_nomic_shadow_final_index_set") as produce:
        result = fixture._call(service)
    produce.assert_not_called()
    assert result["error_code"] == "nomic_shadow_workspace_roster_changed"
    assert result["activation_allowed"] is False
    assert not result.get("request_not_sent")
    assert not result.get("stale_candidate_retained")
