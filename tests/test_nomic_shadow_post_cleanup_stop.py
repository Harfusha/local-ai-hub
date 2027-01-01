import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from local_ai_hub import embeddings, nomic_candidate_execution, service_repository
from tests import test_nomic_shadow_api as api


@pytest.mark.parametrize("stop", ["cancel", "expiry"])
def test_post_cleanup_inventory_stops_after_first_read(stop, monkeypatch):
    clock = SimpleNamespace(now=100.0)
    clock.monotonic = lambda: clock.now
    monkeypatch.setattr(service_repository, "time", clock)
    rows = [
        {"root": "C:/synthetic-a", "workspace": api.WORKSPACE},
        {"root": "C:/synthetic-b", "workspace": "project-112233445566"},
        {"root": "C:/synthetic-c", "workspace": "project-223344556677"},
    ]
    service = api.ShadowServiceTests()._service(
        {"status": "verified", "count": 0, "receipts": []}, project_rows=rows,
    )
    cancelled = threading.Event()
    reads = []
    read_inventory = service.rag.list_original_document_source_receipts

    def inventory(workspace, *, standalone_only):
        reads.append(workspace)
        result = read_inventory(workspace, standalone_only=standalone_only)
        if len(reads) == 4:
            if stop == "cancel":
                cancelled.set()
            else:
                clock.now += 13.0
        return result

    service.rag.list_original_document_source_receipts = inventory
    binding = {"artifact_sha256": "a" * 64}
    completed = {
        "success": True, "candidate_only": True, "production_authorized": False,
        "activation_allowed": False, "full_coverage_verified": False,
        "owner_receipt_verified": True, "standalone_inventory_verified": True,
        "workspace_count": 3, "standalone_receipt_count": 0,
        "index_path": "private-stage.sqlite3", "artifact_binding": binding,
    }
    with patch.object(service_repository, "current_execution_budget", return_value=object()), \
         patch.object(embeddings, "EmbeddingModel", api.ShadowServiceTests._Owner), \
         patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", return_value=completed):
        result = service.prepare_nomic_shadow_index_candidate(
            api.WORKSPACE, "cpu", api.RUN_ID, api.expiry(), wait_timeout=12.0, cancel_event=cancelled,
        )

    assert len(reads) == 4
    assert len(set(reads[:3])) == 3
    assert reads[3] == sorted(reads[:3])[0]
    assert result["success"] is False
    if stop == "cancel":
        assert result["cancelled"] is True
    else:
        assert result["error_code"] == "nomic_shadow_request_expired"
    assert result["stale_candidate_retained"] is True
    assert result["index_path"] == "private-stage.sqlite3"
    assert result["artifact_binding"] == binding
    assert result.get("request_not_sent") is not True
    assert result["activation_allowed"] is False
